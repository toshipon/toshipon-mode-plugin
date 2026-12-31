"""check_evidence.py on small manifests: evidence that does not fit the change must be refused."""

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "check_evidence.py"
sys.path.insert(0, str(SCRIPT.parent))
import check_evidence  # noqa: E402

HEAD, OLD = "a" * 40, "b" * 40
LOG = b"HTTP/1.1 401 Unauthorized\n"


class CheckEvidence(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="check-evidence-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        (self.root / "log.txt").write_bytes(LOG)
        self.manifest = {
            "schema_version": 1,
            "head_sha": HEAD,
            "environment": "staging",
            "observed_at": "2026-01-02T03:04:05Z",
            "checks": [self.passed("expired-token")],
        }

    def passed(self, check_id):
        return {
            "id": check_id,
            "requirement": "期限切れの token を拒否する",
            "operation": "curl -i https://staging.example.invalid/me",
            "expected": "401",
            "observed": "401",
            "status": "PASS",
            "artifacts": [{"path": "log.txt", "sha256": hashlib.sha256(LOG).hexdigest()}],
        }

    def not_passed(self, check_id, status):
        check = {**self.passed(check_id), "status": status, "reason": "権限が無い"}
        del check["artifacts"], check["observed"]
        return check

    def run_check(self, *extra, head=HEAD, environment="staging"):
        path = self.root / "manifest.json"
        path.write_text(json.dumps(self.manifest), encoding="utf-8")
        argv = [sys.executable, str(SCRIPT), str(path), "--head", head]
        done = subprocess.run(
            [*argv, "--environment", environment, *extra],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertTrue(done.stdout, done.stderr)
        return done.returncode, json.loads(done.stdout)

    def assert_refused(self, code, *extra, **expected):
        exit_code, report = self.run_check(*extra, **expected)
        self.assertEqual((exit_code, report["status"]), (1, "REFUSED"), report)
        self.assertEqual([p["code"] for p in report["problems"]], [code])

    def assert_invalid(self, *extra, **expected):
        exit_code, report = self.run_check(*extra, **expected)
        self.assertEqual((exit_code, report["status"]), (2, "INVALID"), report)

    def test_evidence_of_this_head_and_environment_is_accepted(self):
        self.assertEqual(
            self.run_check(), (0, {"status": "ACCEPTED", "problems": [], "exceptions_used": []})
        )

    def test_evidence_of_another_commit_is_refused(self):
        self.manifest["head_sha"] = OLD
        self.assert_refused("stale_head")

    def test_evidence_of_another_environment_is_refused(self):
        self.assert_refused("environment_mismatch", environment="production")

    def test_a_missing_artifact_is_refused(self):
        (self.root / "log.txt").unlink()
        self.assert_refused("artifact_missing")

    def test_an_artifact_changed_after_it_was_recorded_is_refused(self):
        (self.root / "log.txt").write_bytes(LOG + b"edited")
        self.assert_refused("artifact_modified")

    def test_an_artifact_outside_the_manifest_directory_is_refused(self):
        outside = Path(tempfile.mkdtemp(prefix="check-evidence-outside-"))
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        (outside / "log.txt").write_bytes(LOG)
        (self.root / "link.txt").symlink_to(outside / "log.txt")
        for path in (str(outside / "log.txt"), f"../{outside.name}/log.txt", "link.txt"):
            with self.subTest(path=path):
                self.manifest["checks"][0]["artifacts"][0]["path"] = path
                self.assert_refused("artifact_outside")

    def test_a_failure_and_a_check_that_did_not_run_are_told_apart(self):
        for status, code in (
            ("FAIL", "check_failed"),
            ("NOT_RUN", "check_not_run"),
            ("BLOCKED", "check_not_run"),
        ):
            with self.subTest(status=status):
                self.manifest["checks"] = [self.not_passed("expired-token", status)]
                self.assert_refused(code)

    def test_a_manifest_that_does_not_fit_the_schema_is_invalid(self):
        without_artifact = self.passed("x")
        without_artifact["artifacts"] = []
        without_reason = self.not_passed("x", "NOT_RUN")
        del without_reason["reason"]
        for change in (
            {"checks": []},
            {"checks": [without_artifact]},
            {"checks": [without_reason]},
            {"checks": [self.passed("x"), self.passed("x")]},
            {"observed_at": "2026-13-45T00:00:00Z"},
            {"head_sha": None},
            {"token": "extra"},
        ):
            with self.subTest(change=change):
                saved, self.manifest = self.manifest, {**self.manifest, **change}
                self.assert_invalid()
                self.manifest = saved

    def policy(self, *exceptions, required=("expired-token",)):
        value = {"schema_version": 1, "required_checks": [*required], "exceptions": [*exceptions]}
        path = self.root / "policy.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        return ("--policy", str(path))

    def exception(self, expires_on):
        return {
            "id": "expired-token",
            "reason": "staging の権限を申請中",
            "accepted_by": "owner",
            "expires_on": expires_on,
        }

    def test_a_required_check_must_be_recorded(self):
        self.assertEqual(self.run_check(*self.policy())[0], 0)
        self.assert_refused("check_missing", *self.policy(required=("expired-token", "restore")))

    def test_a_required_check_cannot_be_declared_not_applicable(self):
        self.manifest["checks"] = [self.not_passed("expired-token", "NOT_APPLICABLE")]
        self.assertEqual(self.run_check()[0], 0)
        self.assert_refused("check_not_run", *self.policy())

    def test_an_accepted_exception_covers_a_check_that_did_not_run_and_is_reported(self):
        self.manifest["checks"] = [self.not_passed("expired-token", "NOT_RUN")]
        exit_code, report = self.run_check(*self.policy(self.exception("9999-12-31")))
        self.assertEqual((exit_code, report["status"]), (0, "ACCEPTED"), report)
        self.assertEqual(report["exceptions_used"], ["expired-token"])

    def test_an_expired_exception_is_refused(self):
        self.manifest["checks"] = [self.not_passed("expired-token", "NOT_RUN")]
        self.assert_refused("exception_expired", *self.policy(self.exception("2020-01-01")))

    def test_an_exception_holds_through_its_last_day(self):
        self.manifest["checks"] = [self.not_passed("expired-token", "NOT_RUN")]
        policy = {
            "required_checks": ["expired-token"],
            "exceptions": [self.exception("2026-01-02")],
        }
        for day, codes in ((2, []), (3, ["exception_expired"])):
            problems, _ = check_evidence.check(
                self.manifest, self.root, HEAD, "staging", policy, date(2026, 1, day)
            )
            self.assertEqual([p["code"] for p in problems], codes)

    def test_an_exception_does_not_cover_a_failure_or_an_unrecorded_check(self):
        policy = self.policy(self.exception("9999-12-31"))
        self.manifest["checks"] = [self.not_passed("expired-token", "FAIL")]
        self.assert_refused("check_failed", *policy)
        self.manifest["checks"] = [self.passed("other")]
        self.assert_refused("check_missing", *policy)

    def test_a_policy_that_does_not_fit_the_schema_is_invalid(self):
        twice = self.exception("9999-12-31")
        for exceptions, required in (
            ([], ()),
            ([self.exception("2026-02-30")], ("expired-token",)),
            ([twice, twice], ("expired-token",)),
        ):
            with self.subTest(exceptions=exceptions, required=required):
                self.assert_invalid(*self.policy(*exceptions, required=required))
        self.assert_invalid("--policy", str(self.root / "absent.json"))

    def test_an_empty_head_from_the_ci_event_is_invalid(self):
        self.assert_invalid(head="")


if __name__ == "__main__":
    unittest.main()
