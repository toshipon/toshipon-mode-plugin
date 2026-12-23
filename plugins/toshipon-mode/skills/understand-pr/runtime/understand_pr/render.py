"""One self-contained HTML page from a validated analysis.

The page holds the data as JSON inside a script element of type application/json, and the script
of the template builds every element with textContent. No value of the PR reaches innerHTML.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import cast
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "autonomous-improvement" / "runtime"))

from ai_harness import redact as _shapes  # noqa: E402

from .model import MODES, iter_strings  # noqa: E402

TEMPLATE = Path(__file__).resolve().parents[2] / "template" / "page.html"
DATA_MARK = "/*__UNDERSTAND_PR_DATA__*/null"
TITLE_MARK = "__UNDERSTAND_PR_TITLE__"


class RenderError(Exception):
    pass


def permalink(bundle: dict, evidence: dict) -> str:
    """A link pinned to a commit, so it shows what the page was made from."""
    source = evidence.get("source", "file")
    if source == "pr-body":
        return bundle["url"]
    if source == "comment":
        for comment in bundle.get("comments", []):
            if comment.get("id") == evidence.get("id") and comment.get("url"):
                return comment["url"]
        return bundle["url"]
    if source == "commit":
        return f"https://github.com/{bundle['repo']}/commit/{evidence['oid']}"
    if source == "check":
        for check in bundle.get("checks", []):
            if check.get("name") == evidence.get("name") and check.get("url"):
                return check["url"]
        return f"{bundle['url']}/checks"
    sha = bundle[evidence["side"]]["sha"]
    start, end = evidence["lines"]
    anchor = f"#L{start}" if start == end else f"#L{start}-L{end}"
    return f"https://github.com/{bundle['repo']}/blob/{sha}/{quote(evidence['path'])}{anchor}"


def escape_json_for_script(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    for raw, escaped in (
        ("<", "\\u003c"),
        (">", "\\u003e"),
        ("&", "\\u0026"),
        (" ", "\\u2028"),
        (" ", "\\u2029"),
    ):
        text = text.replace(raw, escaped)
    return text


def escape_html(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


def find_denied(value: object, terms: list[str]) -> list[str]:
    lowered = [s.lower() for s in iter_strings(value)]
    return sorted({term for term in terms if any(term in s for s in lowered)})


def linked(item: dict, bundle: dict) -> dict:
    """The item with a link on each piece of evidence, and on a comment who wrote it."""
    writers = {c.get("id"): c.get("author") for c in bundle.get("comments", [])}
    evidence = []
    for entry in item.get("evidence") or []:
        extra = {"url": permalink(bundle, entry)}
        if entry.get("source") == "comment":
            extra["by"] = writers.get(entry.get("id")) or ""
        evidence.append({**entry, **extra})
    return dict(item, evidence=evidence)


def view(analysis: dict, bundle: dict, mode: str) -> dict:
    claims = [linked(claim, bundle) for claim in analysis.get("claims", [])]
    decisions = [
        dict(
            decision,
            why=linked(decision["why"], bundle),
            alternatives=[linked(alt, bundle) for alt in decision["alternatives"]],
        )
        for decision in analysis.get("decisions", [])
    ]
    files = {f["path"]: f for f in bundle.get("files", [])}
    file_rows = []
    for entry in analysis.get("files", []):
        stat = files[entry["path"]]
        side = "base" if stat["status"] == "D" else "head"
        url = (
            f"https://github.com/{bundle['repo']}/blob/{bundle[side]['sha']}/{quote(entry['path'])}"
        )
        file_rows.append(
            dict(
                entry,
                additions=stat["additions"],
                deletions=stat["deletions"],
                status=stat["status"],
                url=url,
            )
        )
    meta = {
        "repo": bundle["repo"],
        "number": bundle["number"],
        "url": bundle["url"],
        "title": bundle["title"],
        "state": bundle.get("state"),
        "author": bundle.get("author"),
        "base": bundle["base"],
        "head": bundle["head"],
        "collected_at": bundle.get("collected_at"),
        "checks": bundle.get("checks", []),
        "linked_docs": bundle.get("linked_docs", []),
        "commits": len(bundle.get("commits", [])),
        "comments": len(bundle.get("comments", [])),
    }
    unavailable = list(bundle.get("unavailable", [])) + list(analysis.get("unavailable", []))
    return dict(
        analysis,
        claims=claims,
        decisions=decisions,
        files=file_rows,
        meta=meta,
        mode=mode,
        unavailable=unavailable,
    )


def render(
    analysis: dict, bundle: dict, mode: str = "both", deny_terms: list[str] | None = None
) -> tuple[str, dict]:
    if mode not in MODES:
        raise RenderError(f"mode must be one of {MODES}")
    data = view(analysis, bundle, mode)
    secrets = sorted({hit for s in iter_strings(data) for hit in _shapes.find_secrets(s)})
    data = cast(dict, _shapes.redact(data))
    denied = find_denied(data, deny_terms or [])
    if denied:
        raise RenderError(f"terms that must not be shared are in the page: {', '.join(denied)}")
    template = TEMPLATE.read_text(encoding="utf-8")
    parts = template.split(DATA_MARK)
    if len(parts) != 2 or parts[0].count(TITLE_MARK) != 1:
        raise RenderError("the template must hold one data mark and one title mark before it")
    title = escape_html(f"PR #{bundle['number']} {data['meta']['title']}")
    page = parts[0].replace(TITLE_MARK, title) + escape_json_for_script(data) + parts[1]
    return page, {"redacted_shapes": secrets}
