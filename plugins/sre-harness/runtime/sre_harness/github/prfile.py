"""Pull requests of any review platform, read from one file (`--pr-file`), behind the same
interface as `GhTransport` and `FixtureTransport`.

The file follows `schemas/pr-input.schema.json`: the repository's label and, per pull request,
its commits, changed files, review threads with their comments, reviews and conversation
comments. Whoever exports from the platform (Azure DevOps, GitLab, Bitbucket, Gerrit) writes it;
this module turns it into the responses GitHub's API would give, so collect, normalize and
every later stage read it through the code and the checks they already have:

- every request is built by the guard functions that check real requests, so this transport
  cannot answer a request the guard would refuse;
- every answer is text in the shape `gh api -i` prints and goes through `parse_response`, with
  its size cap, and listings are paged the way the API pages them;
- a field the file leaves out is left out of the answer, so normalize lists it in `missing`
  instead of receiving a default. Nobody is a member unless the file says so (`association` on
  a comment, or the login in `members`).

Nothing here starts a process or opens a socket.
"""

import json
import math
import os
from pathlib import Path

from .. import guard, records
from ..errors import BoundaryError, InputError
from . import graphql
from .rest import parse_response

SCHEMA = "pr-input"
SOURCE_KIND = "pr-file"
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_PROBLEMS = 5  # schema problems a refusal lists; the rest are not walked
DEFAULT_PER_PAGE = 30  # GitHub's default page size
THREAD_PAGE = 50  # review_threads.graphql: reviewThreads(first: 50), comments(first: 50)
COMMENT_PAGE = 50
MORE_COMMENTS_PAGE = 100  # thread_comments.graphql: comments(first: 100)
LISTINGS = ("pull_reviews", "pull_review_comments", "issue_comments", "pull_commits", "pull_files")
_HOST = "pr-file.invalid"  # only ever inside a Link header, which keeps the page number alone


def _read(path):
    path = Path(path)
    if path.is_symlink():
        raise BoundaryError("refused --pr-file: it is a symlink.")
    if not path.is_file():
        raise InputError(f"--pr-file is not a file: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        handle = os.open(path, flags)
    except OSError as error:
        raise InputError(f"cannot read --pr-file: {error.strerror}") from None
    with os.fdopen(handle, "rb") as stream:
        data = stream.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise InputError(f"--pr-file is over {MAX_FILE_BYTES} bytes.")
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise InputError(f"--pr-file is not UTF-8 JSON: {path}") from None


def _twice(values):
    """The 1-based position of the first value that was already seen, or None."""
    seen = set()
    for position, value in enumerate(values, start=1):
        key = str(value)
        if key in seen:
            return position
        seen.add(key)
    return None


def _check_ids(pull):
    """Ids name one item each: a thread, a comment of any thread, a review, a conversation
    comment. The schema cannot say that, and a second use would silently replace the first.
    The refusal gives the position, not the id: an id is text of the file."""
    threads = pull.get("threads", [])
    kinds = {
        "thread": [thread["id"] for thread in threads],
        "thread comment": [c["id"] for thread in threads for c in thread["comments"]],
        "review": [review["id"] for review in pull.get("reviews", [])],
        "comment": [comment["id"] for comment in pull.get("comments", [])],
    }
    for kind, ids in kinds.items():
        position = _twice(ids)
        if position is not None:
            raise InputError(
                f"--pr-file: in pull request {pull['number']}, {kind} number {position} uses "
                f"an id an earlier {kind} has; ids must be unique in a pull request."
            )


def _user(author):
    """GitHub's `user` for a neutral author: a login, {login, type}, or None (deleted)."""
    if author is None:
        return None
    if isinstance(author, str):
        return {"login": author, "type": "User"}
    return {"login": author["login"], "type": "Bot" if author.get("type") == "bot" else "User"}


def _actor(author):
    user = _user(author)
    return None if user is None else {"login": user["login"], "__typename": user["type"]}


class _Pull:
    """One pull request as the answers GitHub's API would give for it."""

    def __init__(self, value, repo, default_branch, members, ids):
        self.number = number = value["number"]
        self.head = value["head"]["sha"]
        self.state = value["state"]
        self._members = members
        self._ids = ids
        owner_repo: dict = {"full_name": repo}
        if default_branch:
            owner_repo["default_branch"] = default_branch
        base: dict = {"sha": value["base"]["sha"], "repo": owner_repo}
        ref = value["base"].get("ref") or default_branch
        if ref:
            base["ref"] = ref
        times = [value["created_at"], value.get("merged_at")]
        item: dict = {
            "number": number,
            "node_id": f"PF_PR_{number}",
            "title": value.get("title", ""),
            "state": "open" if self.state == "open" else "closed",
            "created_at": value["created_at"],
            "body": value.get("body"),
            "base": base,
            "head": {"sha": self.head, "repo": {"full_name": repo}},
        }
        if "author" in value:
            item["user"] = _user(value["author"])
        if "merged_at" in value or self.state != "merged":
            item["merged_at"] = value.get("merged_at")
        self.answers = {name: [] for name in LISTINGS}
        self.threads = []
        for commit in value.get("commits", []):
            detail = {"message": commit.get("message", "")}
            if "committed_at" in commit:
                when = {"date": commit["committed_at"]}
                detail.update(author=when, committer=when)
                times.append(commit["committed_at"])
            self.answers["pull_commits"].append({"sha": commit["sha"], "commit": detail})
        for changed in value.get("files", []):
            entry = {"filename": changed["path"], "status": changed.get("status", "modified")}
            if "patch" in changed:
                entry["patch"] = changed["patch"]
            self.answers["pull_files"].append(entry)
        for review in value.get("reviews", []):
            entry = self._written(review, f"PF_R_{number}_{review['id']}", "submitted_at")
            entry.update(state=review["state"].upper(), commit_id=self.head)
            entry.setdefault("body", "")
            self.answers["pull_reviews"].append(entry)
            times.append(review.get("submitted_at"))
        for comment in value.get("comments", []):
            entry = self._written(comment, f"PF_IC_{number}_{comment['id']}", "created_at")
            self.answers["issue_comments"].append(entry)
            times.append(comment.get("created_at"))
        for thread in value.get("threads", []):
            self._thread(thread)
            times += [comment.get("created_at") for comment in thread["comments"]]
        item["updated_at"] = value.get("updated_at") or max(time for time in times if time)
        self.item = item

    def _written(self, source, node_id, time_key):
        """The fields a review, a conversation comment and a review comment share in REST."""
        entry = {"id": next(self._ids), "node_id": node_id}
        if "author" in source:
            entry["user"] = _user(source["author"])
        if "body" in source:
            entry["body"] = source["body"]
        if time_key in source:
            entry[time_key] = source[time_key]
            if time_key == "created_at":
                entry["updated_at"] = source[time_key]
        association = self._association(source)
        if association is not None:
            entry["author_association"] = association
        return entry

    def _association(self, source):
        if "association" in source:
            return source["association"].upper()
        user = _user(source.get("author"))
        return "MEMBER" if user is not None and user["login"] in self._members else None

    def _thread(self, thread):
        node_id = f"PF_T_{self.number}_{thread['id']}"
        where = {key: thread[key] for key in ("line",) if key in thread}
        if "original_line" in thread or "line" in thread:
            where["original_line"] = thread.get("original_line", thread.get("line"))
        nodes, root = [], None
        for comment in thread["comments"]:
            comment_node = f"PF_C_{self.number}_{comment['id']}"
            entry = self._written(comment, comment_node, "created_at")
            entry.update(path=thread["path"], commit_id=self.head, **where)
            entry["in_reply_to_id"] = None if root is None else root["id"]
            for key, source in (
                ("diff_hunk", "diff_hunk"),
                ("original_commit_id", "original_commit"),
            ):
                if source in thread:
                    entry[key] = thread[source]
            self.answers["pull_review_comments"].append(entry)
            node = {
                "id": comment_node,
                "databaseId": entry["id"],
                "replyTo": None if root is None else {"id": root["node_id"]},
                "commit": {"oid": self.head},
            }
            for key, source in (("body", "body"), ("createdAt", "created_at")):
                if source in comment:
                    node[key] = comment[source]
            if "author" in comment:
                node["author"] = _actor(comment["author"])
            if "author_association" in entry:
                node["authorAssociation"] = entry["author_association"]
            if "original_commit" in thread:
                node["originalCommit"] = {"oid": thread["original_commit"]}
            nodes.append(node)
            root = root or entry
        shown = {"id": node_id, "path": thread["path"], "comments": nodes}
        for key, source in (
            ("isResolved", "resolved"),
            ("isOutdated", "outdated"),
            ("line", "line"),
        ):
            if source in thread:
                shown[key] = thread[source]
        if "original_line" in where:
            shown["originalLine"] = where["original_line"]
        if "resolved_by" in thread:
            shown["resolvedBy"] = _actor(thread["resolved_by"])
        self.threads.append(shown)


def _http(status, reason, body, headers=()):
    lines = [f"HTTP/2.0 {status} {reason}", "content-type: application/json", *headers]
    return parse_response("\n".join(lines) + "\n\n" + json.dumps(body, ensure_ascii=False))


def _not_found():
    return _http(404, "Not Found", {"message": "Not Found"})


def _offset(cursor, prefix):
    """The position a cursor of ours names, or None for any other text."""
    if cursor is None:
        return 0
    digits = cursor[len(prefix) :] if isinstance(cursor, str) else ""
    if not cursor.startswith(prefix) or not digits.isdigit() or len(digits) > 9:
        return None
    return int(digits)


def _connection(items, start, size, prefix):
    chunk = items[start : start + size]
    more = start + size < len(items)
    return {
        "pageInfo": {"hasNextPage": more, "endCursor": f"{prefix}{start + size}" if more else None},
        "nodes": chunk,
    }


class PrFileTransport:
    source_kind = SOURCE_KIND  # what `source_id` starts with in place of `github`

    def __init__(self, path, repo=None):
        """`repo` is the command's --repo; without one (`spec ingest`, whose manifest names
        the repository per entry) the file's own is used and any other is not found."""
        value = _read(path)
        # A refusal names where the file is wrong and which rule it breaks, never what the
        # file holds there: its text comes from pull requests.
        problems = records.first_violation_paths(SCHEMA, value, MAX_PROBLEMS)
        if problems:
            raise InputError(
                "--pr-file does not follow schemas/pr-input.schema.json: " + "; ".join(problems)
            )
        repo = repo or value["repo"]
        if value["repo"] != repo:
            raise InputError(f"--pr-file is for another repo than --repo {repo}.")
        numbers = [pull["number"] for pull in value["pull_requests"]]
        position = _twice(numbers)
        if position is not None:
            raise InputError(
                f"--pr-file: pull_requests/{position - 1} has the number of an earlier one."
            )
        self.path = Path(path)
        self.owner, self.name = repo.split("/", 1)
        members = frozenset(value.get("members", ()))
        ids = iter(range(1, 2**31))
        self.pulls = {}
        for pull in value["pull_requests"]:
            _check_ids(pull)
            self.pulls[pull["number"]] = _Pull(
                pull, repo, value.get("default_branch"), members, ids
            )
        self.threads = {
            thread["id"]: thread for pull in self.pulls.values() for thread in pull.threads
        }

    def __repr__(self):
        return f"PrFileTransport({str(self.path)!r})"

    def _pull(self, values):
        if (values.get("owner"), values.get("repo")) != (self.owner, self.name):
            return None
        return self.pulls.get(int(values["number"])) if "number" in values else None

    def rest(self, endpoint, values, query):
        guard.rest_path(endpoint, values, query)  # refuses what the real transport would refuse
        values, query = dict(values or {}), dict(query or {})
        if endpoint == "pulls":
            if (values.get("owner"), values.get("repo")) != (self.owner, self.name):
                return _not_found()
            wanted = str(query.get("state", "open"))
            items = [
                pull.item
                for pull in self.pulls.values()
                if wanted == "all" or (pull.state == "open") == (wanted == "open")
            ]
            items.sort(key=lambda item: (item["updated_at"], item["number"]), reverse=True)
            return self._page(items, query)
        pull = self._pull(values)
        if pull is None:
            return _not_found()
        if endpoint == "pull":
            return _http(200, "OK", pull.item)
        if endpoint in LISTINGS:
            return self._page(pull.answers[endpoint], query)
        return _not_found()

    @staticmethod
    def _page(items, query):
        size = int(query.get("per_page", DEFAULT_PER_PAGE))
        page = int(query.get("page", 1))
        last = max(1, math.ceil(len(items) / size))
        headers = []
        if page < last:
            link = f"<https://{_HOST}/?per_page={size}&page={{}}>"
            headers.append(
                f'link: {link.format(page + 1)}; rel="next", {link.format(last)}; rel="last"'
            )
        return _http(200, "OK", items[(page - 1) * size : page * size], headers)

    def graphql(self, name, variables):
        guard.graphql_query(name)
        guard.graphql_fields(variables)
        variables = dict(variables or {})
        if name == graphql.THREADS:
            pull = self._pull(
                {
                    "owner": variables.get("owner"),
                    "repo": variables.get("name"),
                    "number": variables.get("number", 0),
                }
            )
            start = _offset(variables.get("cursor"), "t")
            if pull is None or start is None:
                return _http(200, "OK", {"data": {"repository": {"pullRequest": None}}})
            page = _connection(pull.threads, start, THREAD_PAGE, "t")
            page["nodes"] = [
                {**thread, "comments": _connection(thread["comments"], 0, COMMENT_PAGE, "c")}
                for thread in page["nodes"]
            ]
            found = {"repository": {"pullRequest": {"reviewThreads": page}}}
            return _http(200, "OK", {"data": found})
        thread = self.threads.get(variables.get("thread"))
        start = _offset(variables.get("cursor"), "c")
        if name != graphql.COMMENTS or thread is None or not start:
            return _http(200, "OK", {"data": {"node": None}})
        comments = _connection(thread["comments"], start, MORE_COMMENTS_PAGE, "c")
        return _http(200, "OK", {"data": {"node": {"comments": comments}}})
