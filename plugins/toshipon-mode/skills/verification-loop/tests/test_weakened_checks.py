"""weakened-checks.py against real commits in a throwaway repository."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "weakened-checks.py"
TS_TEST = "it('adds', () => {\n  expect(add(1, 2)).toBe(3);\n  expect(add(0, 0)).toBe(0);\n});\n"
WORKFLOW = "on:\n  pull_request:\njobs:\n  a:\n    steps:\n      - run: make lint\n      - run: make test\n"


class WeakenedChecks(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="weakened-checks-"))
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.git("init", "-q", "-b", "main")
        self.commit(
            {
                "src/add.ts": "export const add = (a, b) => a + b;\n",
                "src/add.test.ts": TS_TEST,
                "tests/test_a.py": "def test_a():\n    assert f() == 1\n    assert g() == 2\n",
                ".github/workflows/ci.yml": WORKFLOW,
            }
        )
        self.git("checkout", "-q", "-b", "change")

    def git(self, *args):
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        argv = ["git", *identity, "-c", "commit.gpgsign=false", *args]
        subprocess.run(argv, cwd=self.repo, check=True, capture_output=True)

    def commit(self, files):
        """{path: text, or None to delete}"""
        for name, text in files.items():
            path = self.repo / name
            if text is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")

    def run_script(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args], cwd=self.repo, capture_output=True, text=True
        )

    def report(self, files):
        self.commit(files)
        done = self.run_script("main")
        self.assertEqual(done.returncode, 0, done.stderr)
        head, *places = done.stdout.splitlines()
        self.assertEqual(head, f"Checks weakened: {len(places)}")
        return places

    def test_a_change_that_keeps_its_checks_reports_zero(self):
        more = TS_TEST.replace("toBe(0);\n", "toBe(0);\n  expect(add(2, 2)).toBe(4);\n")
        self.assertEqual(self.report({"src/add.test.ts": more, "src/b.ts": "export {};\n"}), [])

    def test_fewer_assertions(self):
        (place,) = self.report({"tests/test_a.py": "def test_a():\n    assert f() == 1\n"})
        self.assertEqual(place, "- tests/test_a.py: assertion が減った（削除 1、追加 0）")

    def test_a_loss_in_one_file_is_not_hidden_by_new_tests_in_another(self):
        places = self.report(
            {
                "tests/test_a.py": "def test_a():\n    assert f() == 1\n",
                "tests/test_b.py": "def test_b():\n    assert h() == 3\n    assert i() == 4\n",
            }
        )
        self.assertEqual(len(places), 1)
        self.assertIn("tests/test_a.py", places[0])

    def test_moved_assertions_are_not_a_loss(self):
        moved = {
            "tests/test_a.py": "def test_a():\n    assert f() == 1\n",
            "tests/test_b.py": "def test_b():\n    assert g() == 2\n",
        }
        self.assertEqual(self.report(moved), [])

    def test_a_renamed_test_file_is_not_a_deleted_one(self):
        self.assertEqual(self.report({"src/add.test.ts": None, "src/sum.test.ts": TS_TEST}), [])

    def test_a_deleted_test_file(self):
        (place,) = self.report({"src/add.test.ts": None})
        self.assertEqual(place, "- src/add.test.ts: テストファイルを消した（assertion 2 件）")

    def test_skipped_and_focused_tests(self):
        places = self.report(
            {
                "src/add.test.ts": TS_TEST.replace("it(", "it.skip("),
                "tests/test_c.py": "@pytest.mark.skip\ndef test_c():\n    assert True\n",
            }
        )
        self.assertEqual(
            [place.split(": ")[0] for place in places],
            ["- src/add.test.ts:1", "- tests/test_c.py:1"],
        )

    def test_type_and_lint_bypasses(self):
        source = "// @ts-ignore\nexport const add = (a, b) => (a as any) + b;\n"
        places = self.report({"src/add.ts": source, "src/c.py": "x = f()  # type: ignore\n"})
        self.assertEqual(len(places), 3)

    def test_a_cast_around_a_mock_in_a_test_is_not_a_bypass(self):
        self.assertEqual(self.report({"src/m.test.ts": "mock(auth as any);\n"}), [])

    def test_a_late_import_and_a_comment_are_not_bypasses(self):
        source = "# read as any other file\nfrom a import b  # noqa: E402\n"
        self.assertEqual(self.report({"src/c.py": source}), [])

    def test_a_new_workflow_with_a_filter_takes_nothing_away(self):
        text = WORKFLOW.replace("  pull_request:\n", "  pull_request:\n    paths: [docs/**]\n")
        self.assertEqual(self.report({".github/workflows/docs.yml": text}), [])

    def test_ci_that_runs_less(self):
        lighter = WORKFLOW.replace("      - run: make lint\n", "")
        lighter = lighter.replace(
            "  pull_request:\n", "  pull_request:\n    paths:\n      - src/**\n"
        )
        lighter = lighter.replace("make test", "make test || true")
        places = self.report({".github/workflows/ci.yml": lighter})
        for part in ("CI の step が減った", "失敗を無視する指定", "動く条件を足した"):
            self.assertTrue(any(part in place for place in places), (part, places))

    def test_prose_that_names_a_bypass_is_not_code(self):
        self.assertEqual(self.report({"docs/style.md": "`as any` と `it.skip` は使わない\n"}), [])

    def test_only_the_changes_of_the_branch_are_read(self):
        self.git("checkout", "-q", "main")
        self.commit({"src/add.test.ts": None})
        self.git("checkout", "-q", "change")
        self.assertEqual(self.report({"src/b.ts": "export {};\n"}), [])

    def test_an_unreadable_range_is_an_error_and_not_zero(self):
        done = self.run_script("no-such-ref")
        self.assertEqual((done.returncode, done.stdout), (2, ""))


if __name__ == "__main__":
    unittest.main()
