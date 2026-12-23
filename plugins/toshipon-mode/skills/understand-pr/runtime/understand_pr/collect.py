"""Read-only collection of a PR: metadata, diff, comments, checks and candidate documents.

Everything is fetched with gh and git. What cannot be fetched is recorded in `unavailable` instead
of stopping the run, so the page can say what it does not know.
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from .model import BUNDLE_SCHEMA

PR_FIELDS = (
    "number,title,url,body,state,author,baseRefName,headRefName,baseRefOid,headRefOid,"
    "files,commits,reviews,statusCheckRollup"
)
OUT_DIR = ".understand-pr"
DOC_PATTERN = re.compile(r"(^|/)(docs?|adr|design|rfcs?)/|\.(md|adoc|rst)$", re.IGNORECASE)
ADR_REF = re.compile(r"\bADR[\s-]?0*(\d{1,4})\b")


class CollectError(Exception):
    pass


def run(args: list[str], cwd: Path) -> str:
    done = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    if done.returncode != 0:
        raise CollectError(f"{' '.join(args[:3])}: {done.stderr.strip() or done.returncode}")
    return done.stdout


def _try(unavailable: list[dict], what: str, args: list[str], cwd: Path) -> str | None:
    try:
        return run(args, cwd)
    except CollectError as error:
        unavailable.append({"what": what, "why": str(error)})
        return None


def resolve_pr(target: str | None, cwd: Path) -> str:
    """A PR number or URL as given, or the PR of the current branch."""
    if target:
        return target
    out = run(["gh", "pr", "view", "--json", "number", "-q", ".number"], cwd)
    return out.strip()


def ensure_ignored(root: Path) -> str:
    """Keep generated pages out of commits: add the output directory to .git/info/exclude."""
    probe = subprocess.run(
        ["git", "check-ignore", "-q", f"{OUT_DIR}/probe.html"], cwd=root, capture_output=True
    )
    if probe.returncode == 0:
        return "already ignored"
    git_dir = Path(run(["git", "rev-parse", "--git-common-dir"], root).strip())
    exclude = (root / git_dir if not git_dir.is_absolute() else git_dir) / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    current = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    if f"/{OUT_DIR}/" not in current.splitlines():
        prefix = "" if not current or current.endswith("\n") else "\n"
        exclude.write_text(f"{current}{prefix}/{OUT_DIR}/\n", encoding="utf-8")
    return "added to .git/info/exclude"


def _status_by_path(diff_names: str) -> dict[str, str]:
    statuses: dict[str, str] = {}
    for line in diff_names.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            statuses[parts[-1]] = parts[0][:1]
    return statuses


def _comments(repo: str, number: int, cwd: Path, unavailable: list[dict]) -> list[dict]:
    comments: list[dict] = []
    review = _try(
        unavailable,
        "review comments",
        ["gh", "api", f"repos/{repo}/pulls/{number}/comments", "--paginate", "--slurp"],
        cwd,
    )
    issue = _try(
        unavailable,
        "conversation comments",
        ["gh", "api", f"repos/{repo}/issues/{number}/comments", "--paginate", "--slurp"],
        cwd,
    )
    for kind, raw in (("review", review), ("issue", issue)):
        if raw is None:
            continue
        for page in json.loads(raw):
            for c in page:
                comments.append(
                    {
                        "id": c.get("id"),
                        "kind": kind,
                        "author": (c.get("user") or {}).get("login"),
                        "path": c.get("path"),
                        "line": c.get("line"),
                        "url": c.get("html_url"),
                        "body": c.get("body") or "",
                    }
                )
    return comments


def _checks(rollup: list[dict] | None) -> list[dict]:
    checks = []
    for item in rollup or []:
        checks.append(
            {
                "name": item.get("name") or item.get("context"),
                "status": item.get("status") or item.get("state"),
                "conclusion": item.get("conclusion") or item.get("state"),
                "url": item.get("detailsUrl") or item.get("targetUrl"),
            }
        )
    return checks


def _linked_docs(files: list[dict], texts: list[str], tree: list[str]) -> list[str]:
    docs = [f["path"] for f in files if DOC_PATTERN.search(f["path"])]
    numbers = {int(n) for text in texts for n in ADR_REF.findall(text)}
    for path in tree:
        name = path.rsplit("/", 1)[-1]
        match = re.match(r"0*(\d{1,4})-", name)
        if match and int(match.group(1)) in numbers and "adr" in path.lower() and path not in docs:
            docs.append(path)
    return docs


def collect(target: str | None, root: Path, now: str | None = None) -> dict:
    pr = resolve_pr(target, root)
    data = json.loads(run(["gh", "pr", "view", pr, "--json", PR_FIELDS], root))
    url = data["url"]
    match = re.match(r"https://github\.com/([^/]+/[^/]+)/pull/(\d+)", url)
    if not match:
        raise CollectError(f"not a GitHub PR URL: {url}")
    repo, number = match.group(1), int(match.group(2))
    base, head = data["baseRefOid"], data["headRefOid"]
    unavailable: list[dict] = []

    for sha, ref in ((head, f"pull/{number}/head"), (base, data["baseRefName"])):
        if subprocess.run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=root).returncode:
            _try(unavailable, f"fetch {ref}", ["git", "fetch", "-q", "origin", ref], root)
    names = (
        _try(
            unavailable,
            "file statuses",
            ["git", "diff", "--name-status", "-M", f"{base}...{head}"],
            root,
        )
        or ""
    )
    statuses = _status_by_path(names)
    diff = _try(unavailable, "diff", ["git", "diff", "-M", f"{base}...{head}"], root)
    tree_out = _try(unavailable, "head tree", ["git", "ls-tree", "-r", "--name-only", head], root)
    tree = tree_out.splitlines() if tree_out else []

    files = [
        {
            "path": f["path"],
            "additions": f.get("additions", 0),
            "deletions": f.get("deletions", 0),
            "status": statuses.get(f["path"], "M"),
        }
        for f in data.get("files", [])
    ]
    comments = _comments(repo, number, root, unavailable)
    reviews = [
        {
            "author": (r.get("author") or {}).get("login"),
            "state": r.get("state"),
            "body": r.get("body") or "",
        }
        for r in data.get("reviews", [])
    ]
    checks = _checks(data.get("statusCheckRollup"))
    if not checks:
        unavailable.append({"what": "CI checks", "why": "the PR reports no checks"})
    body = data.get("body") or ""
    texts = [body] + [c["body"] for c in comments]
    bundle = {
        "schema": BUNDLE_SCHEMA,
        "repo": repo,
        "number": number,
        "url": url,
        "title": data.get("title", ""),
        "body": body,
        "state": data.get("state"),
        "author": (data.get("author") or {}).get("login"),
        "base": {"ref": data["baseRefName"], "sha": base},
        "head": {"ref": data["headRefName"], "sha": head},
        "files": files,
        "commits": [
            {
                "oid": c.get("oid"),
                "headline": c.get("messageHeadline", ""),
                "body": c.get("messageBody", ""),
            }
            for c in data.get("commits", [])
        ],
        "comments": comments,
        "reviews": reviews,
        "checks": checks,
        "linked_docs": _linked_docs(files, texts, tree),
        "unavailable": unavailable,
        "collected_at": now or datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    return {"bundle": bundle, "diff": diff or ""}


def workdir(root: Path, bundle: dict) -> Path:
    return root / OUT_DIR / f"pr-{bundle['number']}-{bundle['head']['sha'][:7]}"


def page_path(root: Path, bundle: dict) -> Path:
    return root / OUT_DIR / f"pr-{bundle['number']}-{bundle['head']['sha'][:7]}.html"
