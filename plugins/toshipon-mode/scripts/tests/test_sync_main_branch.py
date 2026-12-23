"""sync-main-branch.sh in throwaway repositories: it must never stop without saying why."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "sync-main-branch.sh"


class SyncMainBranch(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sync-main-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / "repo"
        self.env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            **{f"GIT_{who}_NAME": "t" for who in ("AUTHOR", "COMMITTER")},
            **{f"GIT_{who}_EMAIL": "t@example.invalid" for who in ("AUTHOR", "COMMITTER")},
        }

    def git(self, *args, cwd=None):
        done = subprocess.run(
            ["git", *args],
            cwd=cwd or self.repo,
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def init(self, path):
        path.mkdir()
        self.git("init", "-q", "-b", "main", cwd=path)

    def commit(self, path, name):
        (path / name).write_text(name, encoding="utf-8")
        self.git("add", name, cwd=path)
        self.git("commit", "-q", "-m", name, cwd=path)

    def sync(self):
        return subprocess.run(
            [str(SCRIPT)], cwd=self.repo, env=self.env, capture_output=True, text=True, check=False
        )

    def test_no_main_branch_to_find_is_said(self):
        self.init(self.repo)
        self.commit(self.repo, "a")
        done = self.sync()
        self.assertEqual(done.returncode, 1)
        self.assertIn("メインブランチを検出できませんでした", done.stdout)

    def test_a_repository_without_a_commit_is_said(self):
        self.init(self.repo)
        done = self.sync()
        self.assertEqual(done.returncode, 1)
        self.assertIn("現在のブランチを取得できません", done.stdout)

    def test_the_main_branch_is_merged_into_the_current_one(self):
        origin = self.tmp / "origin"
        self.init(origin)
        self.commit(origin, "a")
        self.git("clone", "-q", str(origin), str(self.repo), cwd=self.tmp)
        self.git("checkout", "-q", "-b", "work")
        self.commit(origin, "b")
        done = self.sync()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.git("branch", "--show-current"), "work")
        self.assertTrue((self.repo / "b").is_file())


if __name__ == "__main__":
    unittest.main()
