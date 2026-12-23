"""scratch.py を CLI として動かし、利用者の作業ツリーと外部に触れないことを確かめる。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "scratch.py"


def git(root: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", *identity, *args], cwd=root, check=True, capture_output=True, text=True).stdout


def cli(*args: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)


class ScratchTest(unittest.TestCase):
    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve() / "source"
        self.root.mkdir()
        git(self.root, "init", "-q", "-b", "main")
        (self.root / ".gitignore").write_text("deps/\n")
        (self.root / "kept.txt").write_text("committed\n")
        (self.root / "gone.txt").write_text("committed\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "first")
        (self.root / "deps").mkdir()
        (self.root / "deps" / "lib.txt").write_text("dependency\n")

    def new(self, *args: str) -> dict:
        done = cli("new", "--root", self.root, *args)
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout)
        self.addCleanup(cli, "clean", report["scratch"])
        return report

    def python(self, report: dict, code: str, *options: str) -> subprocess.CompletedProcess[str]:
        return cli("run", *options, report["scratch"], "--", sys.executable, "-c", code)

    def test_copy_has_uncommitted_changes_and_leaves_the_source_alone(self) -> None:
        (self.root / "kept.txt").write_text("edited\n")
        (self.root / "gone.txt").unlink()
        (self.root / "日本語 new.txt").write_text("untracked\n")
        report = self.new()
        repo = Path(report["repo"])
        self.assertEqual((repo / "kept.txt").read_text(), "edited\n")
        self.assertFalse((repo / "gone.txt").exists())
        self.assertEqual((repo / "日本語 new.txt").read_text(), "untracked\n")
        self.assertEqual(report["ignored_not_copied"], ["deps/"])
        self.assertEqual(git(repo, "remote"), "")
        (repo / "kept.txt").write_text("experiment\n")
        self.assertEqual((self.root / "kept.txt").read_text(), "edited\n")
        done = json.loads(cli("clean", report["scratch"]).stdout)
        self.assertEqual(done, {"removed": True, "source_tree_unchanged": True})
        self.assertFalse(Path(report["scratch"]).exists())
        self.assertEqual(git(self.root, "worktree", "list").count("\n"), 1)

    def test_ref_copies_that_commit_without_local_changes(self) -> None:
        first = git(self.root, "rev-parse", "HEAD").strip()
        (self.root / "kept.txt").write_text("second\n")
        git(self.root, "commit", "-qam", "second")
        (self.root / "kept.txt").write_text("dirty\n")
        report = self.new("--ref", first)
        self.assertEqual((Path(report["repo"]) / "kept.txt").read_text(), "committed\n")

    def test_with_copies_an_ignored_dependency(self) -> None:
        report = self.new("--with", "deps")
        copied = Path(report["repo"]) / "deps" / "lib.txt"
        copied.write_text("changed\n")
        self.assertEqual((self.root / "deps" / "lib.txt").read_text(), "dependency\n")
        self.assertEqual(report["ignored_not_copied"], [])
        self.assertEqual(cli("new", "--root", self.root, "--with", "../").returncode, 3)

    def test_run_returns_output_and_exit_code(self) -> None:
        done = self.python(self.new(), "import os; open('made', 'w').close(); print(os.listdir()); raise SystemExit(7)")
        self.assertIn("made", done.stdout, done.stderr)
        self.assertEqual(done.returncode, 7)

    def test_run_cannot_write_outside_the_scratch(self) -> None:
        report = self.new()
        target = self.root / "kept.txt"
        done = self.python(report, f"open({str(target)!r}, 'w').write('broken')")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("Error", done.stderr)
        self.assertEqual(target.read_text(), "committed\n")

    def test_run_cannot_change_what_clean_trusts(self) -> None:
        report = self.new()
        marker = Path(report["scratch"]) / "scratch.json"
        before = marker.read_text()
        for code in (f"open({str(marker)!r}, 'w').write('{{}}')", f"import os; os.remove({str(marker)!r})"):
            self.assertNotEqual(self.python(report, code).returncode, 0)
        self.assertEqual(marker.read_text(), before)

    def test_copy_does_not_follow_a_symlink_out_of_the_scratch(self) -> None:
        outside = self.root.parent / "outside"
        outside.mkdir()
        (self.root / "link").symlink_to(outside)
        git(self.root, "add", "link")
        git(self.root, "commit", "-qm", "link")
        (self.root / "link").unlink()
        (self.root / "link").mkdir()
        (self.root / "link" / "file.txt").write_text("local\n")
        report = self.new()
        self.assertEqual((Path(report["repo"]) / "link" / "file.txt").read_text(), "local\n")
        self.assertEqual(list(outside.iterdir()), [])

    def test_with_refuses_a_target_behind_an_outside_symlink(self) -> None:
        outside = self.root.parent / "outside"
        (outside / "deps").mkdir(parents=True)
        (self.root / "link").symlink_to(outside)
        git(self.root, "add", "link")
        git(self.root, "commit", "-qm", "link")
        self.assertEqual(cli("new", "--root", self.root, "--with", "link/deps").returncode, 3)

    def test_run_cannot_reach_a_unix_socket_outside(self) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp") as holder, socket.socket(socket.AF_UNIX) as server:
            path = f"{holder}/s"
            server.bind(path)
            server.listen()
            code = f"import socket; socket.socket(socket.AF_UNIX).connect({path!r}); print('connected')"
            done = self.python(self.new(), code)
        self.assertNotIn("connected", done.stdout)
        self.assertIn("Error", done.stderr)

    @unittest.skipUnless(sys.platform == "darwin", "launchd is macOS only")
    def test_run_cannot_ask_launchd_to_run_something(self) -> None:
        label = f"predict-then-run-test-{os.getpid()}"
        self.addCleanup(subprocess.run, ["launchctl", "remove", label], capture_output=True)
        made = self.root.parent / "made-by-launchd"
        report = self.new()
        done = cli("run", report["scratch"], "--", "launchctl", "submit", "-l", label, "--", "/usr/bin/touch", made)
        self.assertNotEqual(done.returncode, 0)
        time.sleep(1)
        self.assertFalse(made.exists())

    def test_shell_heredoc_and_git_work_inside(self) -> None:
        report = self.new()
        script = "cat <<END\nheredoc\nEND\ngit log --format=%s"
        done = cli("run", report["scratch"], "--", "bash", "-c", script)
        self.assertEqual(done.stdout, "heredoc\nfirst\n", done.stderr)

    def test_run_cannot_reach_the_network(self) -> None:
        with socket.create_server(("127.0.0.1", 0)) as server:
            port = server.getsockname()[1]
            code = f"import socket; socket.create_connection(('127.0.0.1', {port}), 3); print('connected')"
            self.assertIn(
                "connected", subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout
            )
            done = self.python(self.new(), code)
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn("connected", done.stdout)
        self.assertIn("Error", done.stderr)

    def test_timeout_stops_the_command_and_its_children(self) -> None:
        report = self.new()
        beat = Path(report["repo"]) / "beat"
        child = "import time\nwhile True: open('beat', 'a').write('x'); time.sleep(0.05)"
        code = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(60)"
        self.assertEqual(self.python(report, code, "--timeout", "2").returncode, 124)
        size = beat.stat().st_size
        self.assertGreater(size, 0)
        time.sleep(0.5)
        self.assertEqual(beat.stat().st_size, size)

    def test_clean_reports_a_changed_source_and_is_repeatable(self) -> None:
        report = self.new()
        locked = Path(report["repo"]) / "locked"
        locked.mkdir()
        (locked / "file").write_text("x")
        locked.chmod(0o500)
        (self.root / "kept.txt").write_text("edited by mistake\n")
        self.assertFalse(json.loads(cli("clean", report["scratch"]).stdout)["source_tree_unchanged"])
        self.assertEqual(cli("clean", report["scratch"]).returncode, 0)

    def test_run_and_clean_refuse_a_directory_they_did_not_make(self) -> None:
        self.assertEqual(cli("clean", self.root).returncode, 3)
        self.assertEqual(cli("run", self.root, "--", "true").returncode, 3)
        self.assertTrue((self.root / "kept.txt").exists())

    def test_run_refuses_when_it_cannot_isolate(self) -> None:
        report = self.new()
        env = {**os.environ, "PATH": "/nonexistent"}
        command = [sys.executable, str(SCRIPT), "run", report["scratch"], "--", sys.executable, "-c", "print('ran')"]
        done = subprocess.run(command, capture_output=True, text=True, env=env)
        self.assertEqual(done.returncode, 3)
        self.assertNotIn("ran", done.stdout)


if __name__ == "__main__":
    unittest.main()
