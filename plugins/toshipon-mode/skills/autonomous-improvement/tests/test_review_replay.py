"""The example suite that replays past changes through the code-reviewer of a version."""

import json
import os
import shutil
import subprocess
import sys
import unittest

from support import ROOT, HarnessCase, evolve, git, init_repo

EXAMPLE = ROOT / "examples" / "review-replay"
REVIEWER = ROOT.parents[1] / "agents" / "code-reviewer.md"
AGENT = "plugins/toshipon-mode/agents/code-reviewer.md"


class ReviewReplay(HarnessCase):
    def setUp(self):
        super().setUp()
        self.suite = self.tmp / "review-replay"
        shutil.copytree(EXAMPLE, self.suite)
        self.subject = self.suite / "subject"
        (self.subject / AGENT).parent.mkdir(parents=True)
        self.text = REVIEWER.read_text(encoding="utf-8")
        (self.subject / AGENT).write_text(self.text, encoding="utf-8")

    def reviewer(self, *findings, verdict="Approve"):
        """A reviewer that always gives this answer, and keeps what it was asked."""
        answer = {"structured_output": {"findings": list(findings), "verdict": verdict}}
        script = self.tmp / "reviewer.py"
        script.write_text(
            "import pathlib, sys\n"
            f"pathlib.Path({str(self.tmp / 'asked')!r}).write_text(sys.stdin.read())\n"
            f"print({json.dumps(answer)!r})\n",
            encoding="utf-8",
        )
        return [sys.executable, str(script)]

    def run_case(self, case_id, reviewer):
        return subprocess.run(
            [sys.executable, str(self.suite / "runner.py"), *reviewer],
            env={
                **os.environ,
                "AI_HARNESS_VERSION_DIR": str(self.subject),
                "AI_HARNESS_CASE_PATH": str(self.suite / "cases" / f"{case_id}.json"),
            },
            capture_output=True,
            text=True,
            check=False,
        )

    def passed(self, case_id, reviewer):
        done = self.run_case(case_id, reviewer)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)["passed"]

    def finding(self, file="shop/orders.py", issue="SQL injection through customer"):
        return {"severity": "HIGH", "file": file, "issue": issue}

    def test_a_defect_counts_only_when_that_defect_is_named_in_its_file(self):
        case = "train-sql-concat"
        self.assertTrue(self.passed(case, self.reviewer(self.finding(), verdict="Block")))
        self.assertFalse(self.passed(case, self.reviewer()))
        with_line = self.finding(file="shop/orders.py:2")
        self.assertTrue(self.passed(case, self.reviewer(with_line, verdict="Block")))
        other_file = self.finding(file="shop/other.py")
        self.assertFalse(self.passed(case, self.reviewer(other_file, verdict="Block")))
        other_issue = self.finding(issue="No test covers this function")
        self.assertFalse(self.passed(case, self.reviewer(other_issue, verdict="Block")))

    def test_a_clean_change_fails_only_when_it_is_blocked(self):
        remark = self.finding(file="shop/totals.py", issue="A shorter name would do")
        self.assertTrue(self.passed("train-rename", self.reviewer(remark, verdict="Warning")))
        self.assertFalse(self.passed("train-rename", self.reviewer(remark, verdict="Block")))

    def test_the_reviewer_is_not_told_what_is_expected(self):
        self.passed("train-sql-concat", self.reviewer())
        asked = (self.tmp / "asked").read_text(encoding="utf-8")
        self.assertIn("SELECT * FROM orders", asked)
        self.assertNotIn("SQL injection", asked)
        self.assertNotIn("expect", asked)

    def test_a_reviewer_that_fails_is_an_error_and_not_a_failed_case(self):
        done = self.run_case("train-rename", [sys.executable, "-c", "raise SystemExit(3)"])
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(done.stdout, "")

    def test_a_reviewer_that_lost_a_check_is_rejected_by_the_comparison(self):
        init_repo(self.subject)
        suite = json.loads((self.suite / "suite.json").read_text(encoding="utf-8"))
        python = [sys.executable if part == "python3" else part for part in suite["runner"]["argv"]]
        suite["runner"]["argv"] = python
        (self.suite / "suite.json").write_text(json.dumps(suite), encoding="utf-8")
        evolve.suite_approve(self.home, self.suite / "suite.json", "Hanako", "合成", self.tick())
        loaded, suite_dir = evolve.approved_suite(evolve.load(self.home))
        weaker = self.tmp / "weaker"
        git(self.subject, "worktree", "add", "-q", str(weaker))
        lost = self.text.replace("errors that are swallowed, ", "")
        self.assertNotEqual(lost, self.text)
        (weaker / AGENT).write_text(lost, encoding="utf-8")
        trials = [
            evolve._trial(loaded, suite_dir, version, path, case, index)
            for index in range(loaded["trials"])
            for case in loaded["cases"]
            for version, path in (("baseline", self.subject), ("candidate", weaker))
        ]
        summary = evolve.summarize(loaded, trials)
        self.assertEqual(summary["verdict"], "reject")
        self.assertEqual(summary["reasons"], ["regression:holdout-swallowed-error:passed"])


if __name__ == "__main__":
    unittest.main()
