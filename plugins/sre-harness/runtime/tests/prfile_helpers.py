"""The pr-input file (`--pr-file`) of a synthetic scenario, written from the same declarations
as its GitHub fixture, so both inputs can be taken through the same stages and compared."""

import json

from examples.synthetic.github_responses import MISSING, _drop_missing

ASSOCIATION = {
    "OWNER": "owner",
    "MEMBER": "member",
    "COLLABORATOR": "collaborator",
    "CONTRIBUTOR": "contributor",
    "FIRST_TIME_CONTRIBUTOR": "first_time_contributor",
    "NONE": "none",
}


def _author(login, bot=False):
    return {"login": login, "type": "bot"} if bot and login else login


def _comment(comment):
    return {
        "id": comment.database_id,
        "author": _author(comment.author, comment.bot),
        "association": ASSOCIATION[comment.association],
        "body": comment.body,
        "created_at": comment.created_at,
    }


def _thread(thread):
    value = {
        "id": thread.node_id,
        "path": thread.path,
        "line": thread.line,
        "original_line": thread.original_line,
        "resolved": thread.resolved,
        "resolved_by": thread.resolved_by if thread.resolved is True else None,
        "outdated": thread.outdated,
        "original_commit": thread.original_commit,
        "comments": [_comment(comment) for comment in thread.comments],
    }
    hunk = thread.diff_hunk or f"@@ -1,3 +1,4 @@ synthetic hunk for {thread.path}"
    return {**value, "diff_hunk": hunk}


def _pull(pull):
    state = "merged" if pull.merged_at else pull.state
    return {
        "number": pull.number,
        "body": pull.body,
        "state": state,
        "author": pull.author,
        "created_at": pull.created_at,
        "updated_at": pull.updated_at,
        "merged_at": pull.merged_at,
        "base": {"sha": pull.base_sha},
        "head": {"sha": pull.head_sha},
        "commits": [
            {
                "sha": item["sha"],
                "message": item["commit"]["message"],
                "committed_at": item["commit"]["committer"]["date"],
            }
            for item in pull.commits
        ],
        "files": [
            {"path": item["filename"], "status": item["status"], "patch": item["patch"]}
            for item in pull.files
        ],
        "threads": [_thread(thread) for thread in pull.threads],
        "reviews": [
            {
                "id": item["id"],
                "author": item["user"]["login"] if item["user"] else None,
                "association": ASSOCIATION[item["author_association"]],
                "state": item["state"].lower(),
                "body": item["body"],
                "submitted_at": item["submitted_at"],
            }
            for item in pull.reviews
        ],
        "comments": [
            {
                "id": item["id"],
                "author": _author(
                    item["user"]["login"] if item["user"] else None,
                    bool(item["user"]) and item["user"]["type"] == "Bot",
                ),
                "association": ASSOCIATION[item["author_association"]],
                "body": item["body"],
                "created_at": item["created_at"],
            }
            for item in pull.issue_comments
        ],
    }


def pr_input(fixture):
    """The neutral form of a GitHubFixture that uses no scenario knob (failures, MISSING)."""
    assert all(pull.head_repo is not MISSING for pull in fixture.pulls)
    return {
        "schema_version": 1,
        "repo": f"{fixture.owner}/{fixture.repo}",
        "pull_requests": [_drop_missing(_pull(pull)) for pull in fixture.pulls],
    }


def write_pr_input(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path
