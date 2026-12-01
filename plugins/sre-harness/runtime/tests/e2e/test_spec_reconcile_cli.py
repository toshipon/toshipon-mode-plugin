"""End-to-end CLI tests for `spec reconcile`, `spec reconcile-confirm`, and the 25-PR benchmark."""

import io
import json

from examples.synthetic import reconciliation_eval
from sre_harness import cli, paths, records
from sre_harness.spec import cli as spec_cli
from sre_harness.spec import reconcile as reconcile_stage


def _run_cli(env, *argv):
    out = io.StringIO()
    code = cli.main(list(argv), env=env, out=out)
    text = out.getvalue()
    start = 0 if text.startswith("{") else text.rfind("\n{\n") + 1
    parsed = json.loads(text[start:]) if text.strip() and (start or text.startswith("{")) else None
    return code, parsed, text


def test_reconcile_cli_workflow_and_tty_gate(tmp_path, monkeypatch):
    env = {"AI_HARNESS_HOME": str(tmp_path / "state")}
    manifest, pr_file, _ = reconciliation_eval.build_scenario(tmp_path / "ws")

    code, ing, _ = _run_cli(
        env, "spec", "ingest", "--manifest", str(manifest), "--pr-file", str(pr_file)
    )
    assert code == 0 and ing["status"] == "complete"
    run_id = ing["run_id"]

    code, ext, _ = _run_cli(env, "spec", "extract", "--run", run_id, "--backend", "stub")
    assert code == 0 and ext["decisions"] >= 6

    code, rec_summary, _ = _run_cli(
        env, "spec", "reconcile", "--run", run_id, "--project", reconciliation_eval.PROJECT
    )
    assert code == 1  # high-risk & conflicts present
    assert rec_summary["metrics"]["explicit_reused"] == 1
    assert rec_summary["metrics"]["batch_eligible"] >= 5
    assert rec_summary["metrics"]["conflicts"] >= 2

    root = paths.state_root(env)
    run_dir = paths.open_run(root, run_id)
    rec = records.read_json(paths.child(run_dir, "reconciliation.json"))
    eligible = [c for c in rec["candidates"] if c["batch_eligible"]]
    target = eligible[0]

    # Non-TTY invocation of reconcile-confirm MUST fail closed with exit 3.
    code, _, _ = _run_cli(
        env,
        "spec",
        "reconcile-confirm",
        "--run",
        run_id,
        "--project",
        reconciliation_eval.PROJECT,
        "--responder",
        "alice",
        "--confirm",
        target["id"],
    )
    assert code == 3

    # At TTY with matching confirmation digest prefix, succeeds and records promoted_to_approved=False.
    monkeypatch.setattr(spec_cli, "_is_terminal", lambda stream: True)
    planned = [
        {
            "candidate_id": target["id"],
            "action": "confirm",
            "confirmation_fingerprint": target["hashes"]["confirmation_fingerprint"],
            "evidence_hash": target["hashes"]["evidence_hash"],
            "policy_hash": target["hashes"]["policy_hash"],
        }
    ]
    digest = reconcile_stage.batch_confirmation_digest(reconciliation_eval.PROJECT, run_id, planned)
    monkeypatch.setattr("builtins.input", lambda _: digest[: reconcile_stage.CONFIRM_LENGTH])
    code, confirmed, _ = _run_cli(
        env,
        "spec",
        "reconcile-confirm",
        "--run",
        run_id,
        "--project",
        reconciliation_eval.PROJECT,
        "--responder",
        "alice",
        "--confirm",
        target["id"],
        "--lock-file",
        str(paths.child(run_dir, "reconciliation.json")),
    )
    assert code == 0
    assert confirmed["promoted_to_approved"] is False
    assert confirmed["items"][0]["candidate_id"] == target["id"]


def test_25_pr_synthetic_benchmark_meets_spec_targets():
    metrics = reconciliation_eval.evaluate()
    imp = metrics["improved"]
    base = metrics["baseline"]
    assert metrics["prs_total"] == 25
    assert imp["extraction_precision"] == 1.0
    assert imp["extraction_recall"] == 1.0
    assert imp["matching_precision"] == 1.0
    assert imp["matching_recall"] == 1.0
    assert imp["false_approved_count"] == 0
    assert imp["missed_conflicts_count"] == 0
    assert imp["reconfirmations_unchanged_rerun"] == 0
    assert imp["reconfirmations_unrelated_pr_update"] == 0
    assert imp["human_confirmation_items_initial"] < base["human_confirmation_items"]
    assert imp["llm_calls"] == 0 and imp["llm_tokens"] == 0
    assert imp["human_review_time_measured"] is None
