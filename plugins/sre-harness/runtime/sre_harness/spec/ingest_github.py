"""GitHub to documents: a PR's body (`github_pr`), conversation comments (`github_issue_comment`),
and optionally (`include_reviews: true`) its reviews (`github_review`) and inline review comments
(`github_review_comment`), read through the same transports as `review collect`.

Only the `pull`, `issue_comments`, `pull_reviews` and `pull_review_comments` GET templates in
`guard.REST_ENDPOINTS` are used. A page that cannot be read is recorded as `input_missing` with
the HTTP reason; nothing is filled in.
"""

import re

from .. import records
from ..github.rest import failure_reason, fetch, link_pages
from . import ingest_file

PER_PAGE = 100
MAX_PAGES = 100
_SHA = re.compile(r"[0-9a-f]{40}")


class _Missing(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _get(transport, limiter, endpoint, values, query, request):
    response = fetch(limiter, request, lambda: transport.rest(endpoint, values, query))
    reason = failure_reason(response)
    if reason is not None:
        raise _Missing(reason)
    try:
        return response, response.data()
    except ValueError:
        raise _Missing("body_not_json") from None


def _login(item):
    user = item.get("user")
    login = user.get("login") if isinstance(user, dict) else None
    return login if isinstance(login, str) and login else "ghost"


def _assoc(item):
    value = item.get("author_association")
    return value if isinstance(value, str) and value else "NONE"


def _pr_document(source_id, repo, number, response, data, now, include_reviews=False):
    missing, sections = [], []
    title = data.get("title")
    if not isinstance(title, str):
        missing.append("title")
        title = ""
    body = data.get("body")
    if isinstance(body, str) and body.strip():
        sections = ingest_file.markdown_sections(body)
    else:
        missing.append("body")
    provenance = {
        "source_id": source_id,
        "locator": f"repos/{repo}/pulls/{number}",
        "content_sha256": records.sha256(response.body),
        "retrieved_at": now,
    }
    head = data["head"].get("sha") if isinstance(data.get("head"), dict) else None
    if isinstance(head, str) and _SHA.fullmatch(head):
        provenance["sha"] = head
    else:
        missing.append("head.sha")
    doc = {
        "kind": "github_pr",
        "title": title[:300],
        "sections": ingest_file.numbered(sections),
        "provenance": provenance,
        "missing": missing,
    }
    if include_reviews:
        meta = {}
        state = data.get("state")
        if isinstance(state, str) and state:
            meta["pr_state"] = state
        merged = bool(data.get("merged") or data.get("merged_at"))
        meta["pr_merged"] = "true" if merged else "false"
        author = _login(data)
        if author:
            meta["pr_author"] = author[:100]
        if meta:
            doc["front_matter"] = meta
    return doc


def _comment_document(source_id, repo, number, items, now, include_reviews=False):
    sections, missing = [], []
    for index, item in enumerate(items):
        if not isinstance(item, dict) or not isinstance(item.get("id"), int):
            missing.append(f"comments[{index}]")
            continue
        login = _login(item)
        body = item.get("body")
        if not isinstance(body, str):
            missing.append(f"comments[{index}].body")
            body = ""
        locator = f"issue_comment {item['id']}"
        if include_reviews:
            locator = f"{locator} assoc={_assoc(item)[:32]}"
        sections.append({"heading": login[:100], "text": body, "locator": locator[:200]})
    return {
        "kind": "github_issue_comment",
        "title": f"{repo}#{number} conversation",
        "sections": ingest_file.numbered(sections),
        "provenance": {
            "source_id": source_id,
            "locator": f"repos/{repo}/issues/{number}/comments",
            "content_sha256": records.fingerprint(items),
            "retrieved_at": now,
        },
        "missing": missing,
    }


def _review_document(source_id, repo, number, items, now):
    sections, missing = [], []
    for index, item in enumerate(items):
        if not isinstance(item, dict) or not isinstance(item.get("id"), int):
            missing.append(f"reviews[{index}]")
            continue
        login = _login(item)
        state = item.get("state")
        state = state if isinstance(state, str) and state else "UNKNOWN"
        body = item.get("body")
        if body is None:
            body = ""
        elif not isinstance(body, str):
            missing.append(f"reviews[{index}].body")
            body = ""
        locator = f"review {item['id']} state={state[:32]} assoc={_assoc(item)[:32]}"
        sections.append({"heading": login[:100], "text": body, "locator": locator[:200]})
    return {
        "kind": "github_review",
        "title": f"{repo}#{number} reviews",
        "sections": ingest_file.numbered(sections),
        "provenance": {
            "source_id": source_id,
            "locator": f"repos/{repo}/pulls/{number}/reviews",
            "content_sha256": records.fingerprint(items),
            "retrieved_at": now,
        },
        "missing": missing,
    }


def _review_comment_document(source_id, repo, number, items, now):
    sections, missing = [], []
    for index, item in enumerate(items):
        if not isinstance(item, dict) or not isinstance(item.get("id"), int):
            missing.append(f"review_comments[{index}]")
            continue
        login = _login(item)
        body = item.get("body")
        if not isinstance(body, str):
            missing.append(f"review_comments[{index}].body")
            body = ""
        path = item.get("path") if isinstance(item.get("path"), str) else ""
        reply_to = item.get("in_reply_to_id")
        parts = [f"review_comment {item['id']}"]
        if path:
            parts.append(f"path={path[:100]}")
        if isinstance(reply_to, int):
            parts.append(f"reply_to={reply_to}")
        parts.append(f"assoc={_assoc(item)[:32]}")
        sections.append({"heading": login[:100], "text": body, "locator": " ".join(parts)[:200]})
    return {
        "kind": "github_review_comment",
        "title": f"{repo}#{number} review comments",
        "sections": ingest_file.numbered(sections),
        "provenance": {
            "source_id": source_id,
            "locator": f"repos/{repo}/pulls/{number}/comments",
            "content_sha256": records.fingerprint(items),
            "retrieved_at": now,
        },
        "missing": missing,
    }


def _paged_list(transport, limiter, source_id, values, endpoint, number, locator_base):
    items, gaps, page = [], [], 1
    while page <= MAX_PAGES:
        query = {"per_page": PER_PAGE, "page": page}
        request = {"kind": "rest", "endpoint": endpoint, "number": number, "page": page}
        locator = f"{locator_base}?page={page}"
        try:
            response, data = _get(transport, limiter, endpoint, values, query, request)
        except _Missing as gap:
            gaps.append({"source_id": source_id, "locator": locator, "reason": gap.reason})
            break
        if not isinstance(data, list):
            gaps.append({"source_id": source_id, "locator": locator, "reason": "unexpected_shape"})
            break
        items += data
        following = link_pages(response.headers.get("link")).get("next")
        if following is None or following <= page:
            break
        page = following
    return items, gaps


def read_pull(transport, limiter, entry, now):
    """(documents, input_missing) for one `{repo, pull, [include_reviews]}` manifest entry."""
    repo, number = entry["repo"], entry["pull"]
    include_reviews = bool(entry.get("include_reviews"))
    owner, name = repo.split("/", 1)
    values = {"owner": owner, "repo": name, "number": number}
    # A pr-file is not GitHub: its documents say so, as its review threads do.
    origin = getattr(transport, "source_kind", "github")
    source_id = f"{origin}:{repo}#{number}"
    request = {"kind": "rest", "endpoint": "pull", "number": number}
    try:
        response, data = _get(transport, limiter, "pull", values, {}, request)
    except _Missing as gap:
        locator = f"repos/{repo}/pulls/{number}"
        return [], [{"source_id": source_id, "locator": locator, "reason": gap.reason}]
    if not isinstance(data, dict):
        locator = f"repos/{repo}/pulls/{number}"
        return [], [{"source_id": source_id, "locator": locator, "reason": "unexpected_shape"}]
    documents = [_pr_document(source_id, repo, number, response, data, now, include_reviews)]
    items, gaps = _paged_list(
        transport,
        limiter,
        source_id,
        values,
        "issue_comments",
        number,
        f"repos/{repo}/issues/{number}/comments",
    )
    documents.append(_comment_document(source_id, repo, number, items, now, include_reviews))
    if include_reviews:
        reviews, review_gaps = _paged_list(
            transport,
            limiter,
            source_id,
            values,
            "pull_reviews",
            number,
            f"repos/{repo}/pulls/{number}/reviews",
        )
        gaps += review_gaps
        documents.append(_review_document(source_id, repo, number, reviews, now))
        rcomments, rcomment_gaps = _paged_list(
            transport,
            limiter,
            source_id,
            values,
            "pull_review_comments",
            number,
            f"repos/{repo}/pulls/{number}/comments",
        )
        gaps += rcomment_gaps
        documents.append(_review_comment_document(source_id, repo, number, rcomments, now))
    return documents, gaps
