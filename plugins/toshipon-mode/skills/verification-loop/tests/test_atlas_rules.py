"""atlas-rules.py with a stand-in for atlas, in a throwaway repository."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "atlas-rules.py"
FAKE = """#!{python}
import os, sys
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(sys.argv[1] + "\\n")
if sys.argv[1] == "index":
    sys.exit(int(os.environ.get("FAKE_INDEX", "0")))
print(os.environ["FAKE_RULES"])
sys.exit(int(os.environ["FAKE_CODE"]))
"""


def rule(outcome, line=9):
    said = f"Rule at {line}: {outcome}."
    return {"outcome": outcome, "path": "docs/adr/2.md", "lines": {"start": line}, "said": said}


class AtlasRules(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="atlas-rules-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo, self.bin, self.log = self.tmp / "repo", self.tmp / "bin", self.tmp / "log"
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        (self.repo / ".atlas").mkdir()
        (self.repo / ".atlas" / "config.json").write_text("{}")
        (self.repo / ".gitignore").write_text(".atlas/\n")
        self.bin.mkdir()
        (self.bin / "git").symlink_to(shutil.which("git"))
        (self.bin / "atlas").write_text(FAKE.format(python=sys.executable))
        (self.bin / "atlas").chmod(0o755)

    def run_script(self, output="", code=0, index=0):
        """(lines printed, atlas commands called). The exit code is 0 in every case."""
        env = {
            **os.environ,
            "PATH": str(self.bin),
            "FAKE_LOG": str(self.log),
            "FAKE_RULES": output,
            "FAKE_CODE": str(code),
            "FAKE_INDEX": str(index),
        }
        done = subprocess.run(
            [sys.executable, str(SCRIPT)], cwd=self.repo, env=env, capture_output=True, text=True
        )
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        called = self.log.read_text().split() if self.log.exists() else []
        return done.stdout.splitlines(), called

    def rules(self, *rules, ok=True):
        return self.run_script(json.dumps({"ok": ok, "rules": rules}), code=0 if ok else 1)[0]

    def test_a_repository_without_a_configuration_is_left_alone(self):
        (self.repo / ".atlas" / "config.json").unlink()
        self.assertEqual(self.run_script(), ([], []))

    def test_an_environment_without_atlas_is_left_alone(self):
        (self.bin / "atlas").unlink()
        self.assertEqual(self.run_script(), ([], []))

    def test_no_index_is_written_where_git_would_see_it(self):
        (self.repo / ".gitignore").unlink()
        lines, called = self.run_script()
        self.assertIn("未確認", lines[0])
        self.assertEqual(called, [])

    def test_conflicts_are_listed_and_rules_that_hold_are_not(self):
        lines = self.rules(rule("holds", 3), rule("replaced", 4), rule("conflict"), ok=False)
        self.assertEqual(
            lines,
            [
                "ADR rules: 食い違い 1 件（規則 3 件）",
                "- [conflict] docs/adr/2.md:9: Rule at 9: conflict.",
            ],
        )

    def test_no_conflict_and_no_rules_are_told_apart(self):
        self.assertEqual(self.rules(rule("holds")), ["ADR rules: 食い違い 0 件（規則 1 件）"])
        self.assertEqual(self.rules(), ["ADR rules: 規則を持つ ADR は無い"])

    def test_a_check_that_fails_without_a_conflict_is_not_called_clean(self):
        (line,) = self.rules(rule("holds"), ok=False)
        self.assertIn("ほかの理由で --check が通らない", line)

    def test_a_failure_with_the_exit_code_of_a_conflict_is_not_a_conflict(self):
        lines, _ = self.run_script("error: something else", code=1)
        self.assertEqual(lines, ["ADR rules: 未確認（atlas rules の結果を読めなかった）"])
        lines, called = self.run_script(index=1)
        self.assertEqual(lines, ["ADR rules: 未確認（atlas index が失敗した）"])
        self.assertEqual(called[-1], "index")


if __name__ == "__main__":
    unittest.main()
