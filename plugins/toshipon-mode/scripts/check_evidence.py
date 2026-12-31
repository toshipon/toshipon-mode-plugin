#!/usr/bin/env python3
"""Check a verification evidence manifest against the commit and environment it must describe.

It checks that the record fits the change, not that the record is true. No network, no LLM.
Exit code: 0 = ACCEPTED, 1 = REFUSED (see problems), 2 = INVALID input.
"""

import argparse
import hashlib
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

SCHEMA = (
    Path(__file__).resolve().parents[1]
    / "skills/toshipon-mode/references/verification-evidence.schema.json"
)
REFUSED_STATUS = {"FAIL": "check_failed", "BLOCKED": "check_not_run", "NOT_RUN": "check_not_run"}


def load(path, definition):
    from jsonschema import Draft202012Validator

    value = json.loads(Path(path).read_text(encoding="utf-8"))
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    validator = Draft202012Validator({**schema, "$ref": f"#/$defs/{definition}"})
    errors = [f"{e.json_path}: {e.message}" for e in validator.iter_errors(value)]
    if errors:
        raise ValueError(f"{path}: " + "; ".join(errors))
    return value


def unique(items, what):
    by_id = {item["id"]: item for item in items}
    if len(by_id) != len(items):
        raise ValueError(f"{what} IDs must be unique")
    return by_id


def problem(code, subject):
    return {"code": code, "subject": subject}


def check_artifact(root, artifact):
    path = (root / artifact["path"]).resolve()
    if not path.is_relative_to(root):
        return "artifact_outside"
    if not path.is_file():
        return "artifact_missing"
    if hashlib.sha256(path.read_bytes()).hexdigest() != artifact["sha256"]:
        return "artifact_modified"
    return None


def check(manifest, root, head, environment, policy, today):
    """(every reason to refuse the manifest, IDs of the checks an exception let through)."""
    datetime.fromisoformat(manifest["observed_at"].replace("Z", "+00:00"))
    checks = unique(manifest["checks"], "check")
    exceptions = unique(policy["exceptions"], "exception")
    last_day = {key: date.fromisoformat(e["expires_on"]) for key, e in exceptions.items()}
    required = set(policy["required_checks"])
    problems, used = [], []
    if manifest["head_sha"] != head:
        problems.append(problem("stale_head", manifest["head_sha"]))
    if manifest["environment"] != environment:
        problems.append(problem("environment_mismatch", manifest["environment"]))
    problems += [problem("check_missing", key) for key in sorted(required - checks.keys())]
    for key, item in checks.items():
        code = REFUSED_STATUS.get(item["status"])
        if item["status"] == "NOT_APPLICABLE" and key in required:
            code = "check_not_run"
        # An exception accepts that a check did not run. It never accepts a failure.
        if code == "check_not_run" and key in exceptions:
            code = "exception_expired" if last_day[key] < today else None
            if code is None:
                used.append(key)
        if code:
            problems.append(problem(code, key))
        for artifact in item.get("artifacts", []):
            code = check_artifact(root, artifact)
            if code:
                problems.append(problem(code, f"{key}: {artifact['path']}"))
    return problems, used


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--head", required=True, help="commit the evidence must describe (40 hex)")
    parser.add_argument("--environment", required=True, help="environment it must describe")
    parser.add_argument("--policy", type=Path, help="required checks and accepted exceptions")
    args = parser.parse_args()
    try:
        if not re.fullmatch(r"[0-9a-f]{40}", args.head):
            raise ValueError("--head must be a full commit SHA")
        manifest = load(args.manifest, "manifest")
        policy = {"required_checks": [], "exceptions": []}
        if args.policy:
            policy = load(args.policy, "policy")
        root = args.manifest.resolve().parent
        today = datetime.now(timezone.utc).date()
        problems, used = check(manifest, root, args.head, args.environment, policy, today)
        status = "REFUSED" if problems else "ACCEPTED"
        report = {"status": status, "problems": problems, "exceptions_used": used}
    except (ImportError, OSError, ValueError, RecursionError) as e:
        report = {"status": "INVALID", "error": f"{type(e).__name__}: {e}"}
    print(json.dumps(report, ensure_ascii=False))
    return {"ACCEPTED": 0, "REFUSED": 1, "INVALID": 2}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
