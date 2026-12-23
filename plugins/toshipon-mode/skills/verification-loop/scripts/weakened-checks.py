#!/usr/bin/env python3
"""List the places where a change may weaken a check: tests, types, lint, CI. For a person to read.

    weakened-checks.py <base> [<head>]     what <head> (default HEAD) changed since it left <base>

It reports and does not judge: the exit code is 0 whatever it finds, and 2 when git cannot read
the range. It sees shapes of lines only: an expectation loosened in place, a lower coverage
threshold or a wider ignore list in a configuration file goes unseen.
"""

import re
import subprocess
import sys
from collections import Counter

TEST_FILE = re.compile(
    r"(^|/)(tests?|__tests__|specs?)/.*\.([cm]?[jt]sx?|py|go|rb|sh)$"
    r"|\.(test|spec)\.[cm]?[jt]sx?$|_test\.(go|py)$|(^|/)test_[^/]*\.py$|_spec\.rb$|selftest\.sh$"
)
CODE_FILE = re.compile(r"\.([cm]?[jt]sx?|py|go|rb|sh)$")
CI_FILE = re.compile(r"(^|/)\.github/workflows/[^/]+\.ya?ml$|(^|/)\.gitlab-ci\.yml$")
ASSERTION = re.compile(
    r"\bexpect(\.\w+)*\(|\bassert\w*\b|\brequire\.\w+\(t\b|\bt\.(Error|Fatal)f?\(|\|\| fail\b"
)
SKIP = re.compile(
    r"\b(it|test|describe|context)(\.\w+)*\.(skip|only|todo|fixme)\b|\bx(it|describe|test)\("
    r"|\bt\.Skip(f|Now)?\(|\bpytest\.(mark\.)?(skip|skipif|xfail)\b|\.skipTest\("
    r"|@(unittest\.)?(skip|skipIf|skipUnless|expectedFailure)\b"
)
# Left out: "as any other" in a comment, and the noqa codes about where an import stands.
BYPASS = re.compile(
    r"@ts-(ignore|expect-error|nocheck)|\bas any\b(?!\s+(?!as\b)\w)|eslint-disable|biome-ignore|rubocop:disable"
    r"|#\s*(type|pyright):\s*ignore|#\s*noqa(?!:\s*(E402|F401|F811)\b)|//\s*nolint|#\s*pragma:\s*no cover"
)
CI_OPTIONAL = re.compile(r"continue-on-error:\s*true|\|\|\s*true\b|--passWithNoTests")
CI_FILTER = re.compile(r"^\s*(paths|paths-ignore|branches-ignore):")
CI_STEP = re.compile(r"^\s*(-\s+)?(run|uses):")
HUNK = re.compile(r"^@@ -\S+ \+(\d+)")


def read_diff(base, head):
    """[{path, new, deleted, added: [(line number, text)], removed: [text]}] of the text files."""
    argv = ["git", "-c", "core.quotepath=off", "diff", "--no-ext-diff", "--no-color", "-U0", "-M"]
    done = subprocess.run([*argv, f"{base}...{head}", "--"], capture_output=True, check=False)
    if done.returncode != 0:
        print(done.stderr.decode("utf-8", "replace").strip(), file=sys.stderr)
        raise SystemExit(2)
    files, current, number = [], None, None
    for line in done.stdout.decode("utf-8", "replace").split("\n"):
        if line.startswith("diff --git "):
            current, number = (
                {"path": "", "new": False, "deleted": False, "added": [], "removed": []},
                None,
            )
            files.append(current)
        elif current is None:
            continue
        elif match := HUNK.match(line):
            number = int(match.group(1))
        elif number is None:  # the header of the file, before its first hunk
            if line.startswith("deleted file"):
                current["deleted"] = True
            elif line.startswith("new file"):
                current["new"] = True
            elif line.startswith(("--- a/", "+++ b/")):
                current["path"] = line[6:].rstrip("\t")
        elif line.startswith("+"):
            current["added"].append((number, line[1:]))
            number += 1
        elif line.startswith("-"):
            current["removed"].append(line[1:])
    return files


def drop_moved(files):
    """Forget lines removed in one place and added in another: a moved check is not a weaker one."""
    removed = Counter(text.strip() for file in files for text in file["removed"])
    added = Counter(text.strip() for file in files for _, text in file["added"])
    moved_out, moved_in = removed & added, removed & added

    def fresh(text, budget):
        if budget[text.strip()]:
            budget[text.strip()] -= 1
            return False
        return True

    for file in files:
        file["removed"] = [text for text in file["removed"] if fresh(text, moved_out)]
        file["added"] = [(n, text) for n, text in file["added"] if fresh(text, moved_in)]


def count(pattern, texts):
    return sum(bool(pattern.search(text)) for text in texts)


def weakened(files):
    """[(place, what, the line or None)]."""
    found = []

    def lines(file, pattern, what):
        found.extend(
            (f"{file['path']}:{number}", what, text.strip()[:120])
            for number, text in file["added"]
            if pattern.search(text)
        )

    drop_moved(files)
    for file in files:
        path, added = file["path"], [text for _, text in file["added"]]
        if TEST_FILE.search(path):
            lost, gained = count(ASSERTION, file["removed"]), count(ASSERTION, added)
            if file["deleted"]:
                if file["removed"]:
                    found.append((path, f"テストファイルを消した（assertion {lost} 件）", None))
            elif lost > gained:
                found.append((path, f"assertion が減った（削除 {lost}、追加 {gained}）", None))
            lines(file, SKIP, "テストを飛ばす、または絞る指定を足した")
        elif CODE_FILE.search(path):  # a cast or an ignore around a mock is normal in a test
            lines(file, BYPASS, "型検査・lint・coverage の対象から外した")
        if CI_FILE.search(path):
            lost, gained = count(CI_STEP, file["removed"]), count(CI_STEP, added)
            if file["deleted"]:
                found.append((path, "CI の定義を消した", None))
            elif lost > gained:
                found.append((path, f"CI の step が減った（削除 {lost}、追加 {gained}）", None))
            lines(file, CI_OPTIONAL, "CI の失敗を無視する指定を足した")
            if not file["new"]:
                lines(file, CI_FILTER, "CI が動く条件を足した")
    return found


def main(argv):
    if len(argv) not in (1, 2) or argv[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        raise SystemExit(2)
    found = weakened(read_diff(argv[0], argv[1] if len(argv) == 2 else "HEAD"))
    print(f"Checks weakened: {len(found)}")
    for place, what, text in found:
        print(f"- {place}: {what}" + (f": {text}" if text else ""))


if __name__ == "__main__":
    main(sys.argv[1:])
