"""understand-pr: collect a PR, check an analysis of it, render one HTML page, and check the page.

    collect [PR] [--root DIR]                 -> .understand-pr/pr-<n>-<sha7>/{bundle.json,pr.diff}
    validate --work DIR                       -> errors of analysis.json against bundle.json
    render --work DIR [--mode M] [--deny-terms FILE] -> .understand-pr/pr-<n>-<sha7>.html
    locate --work DIR --path P --quote Q [--side head|base] -> line ranges that hold the quote
    check --html FILE [--no-browser] [--screenshots DIR]

Every command prints one JSON object and exits non-zero when something is wrong.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from . import check as page_check
from . import collect as collector
from .model import MODES, normalize, uncovered, validate
from .render import RenderError, render


def _emit(value: dict, code: int = 0) -> int:
    print(json.dumps(value, ensure_ascii=False, indent=2))
    return code


def _reader(root: Path):
    def read_file(sha: str, path: str):
        done = subprocess.run(["git", "show", f"{sha}:{path}"], cwd=root, capture_output=True)
        if done.returncode != 0:
            return None
        return done.stdout.decode("utf-8", errors="replace")

    return read_file


def _load(work: Path) -> tuple[dict, dict]:
    bundle = json.loads((work / "bundle.json").read_text(encoding="utf-8"))
    analysis = json.loads((work / "analysis.json").read_text(encoding="utf-8"))
    return bundle, analysis


def cmd_collect(args) -> int:
    root = Path(args.root).resolve()
    try:
        result = collector.collect(args.pr, root)
    except collector.CollectError as error:
        return _emit({"ok": False, "error": str(error)}, 1)
    bundle = result["bundle"]
    ignored = collector.ensure_ignored(root)
    work = collector.workdir(root, bundle)
    work.mkdir(parents=True, exist_ok=True)
    (work / "bundle.json").write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (work / "pr.diff").write_text(result["diff"], encoding="utf-8")
    return _emit(
        {
            "ok": True,
            "work": str(work),
            "repo": bundle["repo"],
            "number": bundle["number"],
            "head": bundle["head"]["sha"],
            "files": len(bundle["files"]),
            "comments": len(bundle["comments"]),
            "checks": len(bundle["checks"]),
            "linked_docs": bundle["linked_docs"],
            "unavailable": bundle["unavailable"],
            "output_ignored": ignored,
        }
    )


def cmd_validate(args) -> int:
    work = Path(args.work).resolve()
    bundle, analysis = _load(work)
    errors = validate(analysis, bundle, _reader(Path(args.root).resolve()))
    return _emit(
        {"ok": not errors, "errors": errors, "uncovered": uncovered(analysis)}, 1 if errors else 0
    )


def cmd_render(args) -> int:
    work = Path(args.work).resolve()
    root = Path(args.root).resolve()
    bundle, analysis = _load(work)
    errors = validate(analysis, bundle, _reader(root))
    if errors:
        return _emit({"ok": False, "errors": errors}, 1)
    terms: list[str] = []
    if args.deny_terms:
        try:
            lines = Path(args.deny_terms).expanduser().read_text(encoding="utf-8").splitlines()
        except OSError as error:
            return _emit(
                {
                    "ok": False,
                    "errors": [f"--deny-terms takes a file of one term per line: {error}"],
                },
                2,
            )
        terms = [
            line.strip().lower() for line in lines if line.strip() and not line.startswith("#")
        ]
    try:
        page, notes = render(analysis, bundle, args.mode, terms)
    except RenderError as error:
        return _emit({"ok": False, "errors": [str(error)]}, 1)
    out = Path(args.out).resolve() if args.out else collector.page_path(root, bundle)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return _emit({"ok": True, "html": str(out), "uncovered": uncovered(analysis), **notes})


def locate_quote(text: str, quote: str) -> list[list[int]]:
    """Every [start, end] range of lines whose text holds the quote, whitespace ignored."""
    wanted = normalize(quote)
    if not wanted:
        return []
    flat: list[str] = []
    line_of: list[int] = []
    for number, line in enumerate(text.splitlines(), start=1):
        for word in line.split():
            if flat:
                flat.append(" ")
                line_of.append(number)
            flat.extend(word)
            line_of.extend([number] * len(word))
    joined = "".join(flat)
    found: list[list[int]] = []
    at = joined.find(wanted)
    while at >= 0:
        span = [line_of[at], line_of[at + len(wanted) - 1]]
        if span not in found:
            found.append(span)
        at = joined.find(wanted, at + 1)
    return found


def cmd_locate(args) -> int:
    work = Path(args.work).resolve()
    bundle = json.loads((work / "bundle.json").read_text(encoding="utf-8"))
    text = _reader(Path(args.root).resolve())(bundle[args.side]["sha"], args.path)
    if text is None:
        return _emit({"ok": False, "error": f"{args.path} is not at {args.side}"}, 1)
    found = locate_quote(text, args.quote)
    return _emit({"ok": bool(found), "lines": found}, 0 if found else 1)


def cmd_check(args) -> int:
    path = Path(args.html)
    result = page_check.static_check(path.read_text(encoding="utf-8"))
    result.pop("data", None)
    ok = result["ok"]
    if not args.no_browser:
        chrome = page_check.find_chrome()
        if chrome is None:
            result["browser"] = "skipped: no Chrome found (set UNDERSTAND_PR_CHROME)"
        else:
            shots = Path(args.screenshots) if args.screenshots else None
            result["browser"] = page_check.browser_check(path, chrome, shots)
            ok = ok and all(view["ok"] for view in result["browser"].values())
    result["ok"] = ok
    return _emit(result, 0 if ok else 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="understand-pr")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("collect")
    p.add_argument("pr", nargs="?")
    p.add_argument("--root", default=".")
    p.set_defaults(func=cmd_collect)
    p = sub.add_parser("validate")
    p.add_argument("--work", required=True)
    p.add_argument("--root", default=".")
    p.set_defaults(func=cmd_validate)
    p = sub.add_parser("render")
    p.add_argument("--work", required=True)
    p.add_argument("--root", default=".")
    p.add_argument("--mode", choices=MODES, default="both")
    p.add_argument("--deny-terms")
    p.add_argument("--out")
    p.set_defaults(func=cmd_render)
    p = sub.add_parser("locate")
    p.add_argument("--work", required=True)
    p.add_argument("--root", default=".")
    p.add_argument("--side", choices=("head", "base"), default="head")
    p.add_argument("--path", required=True)
    p.add_argument("--quote", required=True)
    p.set_defaults(func=cmd_locate)
    p = sub.add_parser("check")
    p.add_argument("--html", required=True)
    p.add_argument("--no-browser", action="store_true")
    p.add_argument("--screenshots")
    p.set_defaults(func=cmd_check)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
