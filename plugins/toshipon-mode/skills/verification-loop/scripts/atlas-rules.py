#!/usr/bin/env python3
"""Report where the working tree departs from the rules of its decision records (Context Atlas).

It reports and does not judge: the exit code is always 0. Without `atlas` on PATH, or without
.atlas/config.json in the repository, it does nothing and prints nothing.
"""

import json
import shutil
import subprocess
from pathlib import Path

QUIET = ("holds", "replaced")


def run(*argv):
    return subprocess.run(argv, capture_output=True, text=True, errors="replace", check=False)


def report(root):
    """The lines to show for a repository that has an atlas configuration."""
    # `atlas index` writes under .atlas/. Where git would see that, it is not run.
    if run("git", "-C", root, "check-ignore", "-q", ".atlas/atlas-index.json").returncode != 0:
        return ["ADR rules: 未確認（.atlas/ が gitignore に無いので、索引を作らなかった）"]
    if run("atlas", "index", "--dir", root).returncode != 0:
        return ["ADR rules: 未確認（atlas index が失敗した）"]
    # Exit 1 means a conflict and also any other failure, so the document decides, not the code.
    done = run("atlas", "rules", "--check", "--json", "--lang", "en", "--dir", root)
    try:
        document = json.loads(done.stdout)
        rules = [
            (r["outcome"], r["path"], r["lines"]["start"], r["said"]) for r in document["rules"]
        ]
        ok = document["ok"]
    except (ValueError, KeyError, TypeError):
        return ["ADR rules: 未確認（atlas rules の結果を読めなかった）"]
    if not rules:
        return ["ADR rules: 規則を持つ ADR は無い"]
    conflicts = sum(outcome == "conflict" for outcome, *_ in rules)
    head = f"ADR rules: 食い違い {conflicts} 件（規則 {len(rules)} 件）"
    if not ok and not conflicts:
        head += "。ほかの理由で --check が通らない。`atlas rules` で確かめる"
    shown = [f"- [{o}] {path}:{line}: {said}" for o, path, line, said in rules if o not in QUIET]
    return [head, *shown]


def main():
    top = run("git", "rev-parse", "--show-toplevel")
    root = top.stdout.strip()
    if top.returncode != 0 or not (Path(root) / ".atlas" / "config.json").is_file():
        return
    if shutil.which("atlas"):
        print("\n".join(report(root)))


if __name__ == "__main__":
    main()
