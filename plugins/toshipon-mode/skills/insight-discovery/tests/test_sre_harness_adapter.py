"""The `sre_harness` adapter: how the runs of another harness ended, as counted evidence
made of fixed labels only. Everything here is synthetic."""

import json

from support import InsightCase, pipeline


def write_run(home, run_id, **files):
    run = home / "sre-harness" / "runs" / run_id
    run.mkdir(parents=True)
    for name, value in files.items():
        name = name.replace("_json", ".json").replace("_jsonl", ".jsonl").replace("_", "-")
        text = (
            "".join(json.dumps(row) + "\n" for row in value)
            if name.endswith(".jsonl")
            else json.dumps(value)
        )
        (run / name).write_text(text, encoding="utf-8")
    return run


REVIEW = "run-20260105T000000Z-0000aaaa"
SPEC = "run-20260106T000000Z-0000bbbb"
IAC = "run-20260107T000000Z-0000cccc"


class SreHarnessRuns(InsightCase):
    def synthetic_runs(self):
        write_run(
            self.home,
            REVIEW,
            collect_json={"status": "partial", "repo": "example-org/demo", "missing": [{"x": 1}]},
            timings_jsonl=[
                {"stage": "collect", "exit_code": 1, "seconds": 1.0},
                {"stage": "normalize", "exit_code": 0, "seconds": 0.1},
                {"stage": "analyze", "exit_code": 3, "seconds": 0.2},
                {"stage": "classify", "exit_code": 2, "seconds": 0.2},
                {"stage": "evaluate", "exit_code": 0, "seconds": 0.3, "outcome": "unevaluable"},
            ],
        )
        # The file with the measured results is not opened: unreadable, it stops nothing
        # and is not counted as a file the adapter could not understand.
        results = self.home / "sre-harness" / "runs" / REVIEW / "evaluation.json"
        results.write_bytes(b"\xff\xfe FREE TEXT {broken")
        write_run(
            self.home,
            SPEC,
            ingest_json={"status": "partial"},
            findings_json={"status": "stale", "repo": "example-org/demo", "findings": []},
            audit_json={"status": "blocked", "blocking": ["FREE TEXT"]},
        )
        write_run(
            self.home,
            IAC,
            transition_check_json={"status": "violations"},
            risk_json={"status": "unevaluable", "unevaluable_reason": "FREE TEXT"},
        )

    def test_how_runs_ended_becomes_counted_evidence_without_any_text(self):
        self.synthetic_runs()
        stats = self.ingest("sre_harness")
        self.assertEqual(stats["added"], 10)
        self.assertNotIn("format_unrecognized", stats)
        items = list(self.state()["evidence"].values())
        labels = sorted(item["label"] for item in items)
        self.assertEqual(
            labels,
            [
                "sre:iac_risk:unevaluable",
                "sre:iac_validate:violations",
                "sre:review_analyze:exit_3",
                "sre:review_classify:exit_2",
                "sre:review_collect:exit_1",
                "sre:review_collect:partial",
                "sre:review_evaluate:unevaluable",
                "sre:spec_analyze:stale",
                "sre:spec_audit:blocked",
                "sre:spec_ingest:partial",
            ],
        )
        stored = json.dumps(items, ensure_ascii=False)
        for leaked in ("FREE TEXT", "example-org", REVIEW, SPEC, IAC):
            self.assertNotIn(leaked, stored)
        self.assertTrue(all("text" not in item for item in items))
        self.assertEqual({item["classification"] for item in items}, {"internal"})
        self.assertEqual({item["context"]["domain_tag"] for item in items}, {"sre-harness"})
        self.assertEqual(len({item["context"]["task_key"] for item in items}), 3)
        kinds = {item["label"]: item["kind"] for item in items}
        self.assertEqual(kinds["sre:review_evaluate:unevaluable"], "constraint")
        self.assertEqual(kinds["sre:review_analyze:exit_3"], "failure")

    def test_the_same_runs_twice_add_nothing(self):
        self.synthetic_runs()
        self.ingest("sre_harness")
        again = self.ingest("sre_harness")
        self.assertEqual(again.get("added", 0), 0)
        self.assertEqual(again["duplicate"], 10)

    def test_a_clean_run_and_no_runs_add_nothing(self):
        self.assertEqual(self.ingest("sre_harness"), {"source_missing": 1})
        write_run(
            self.home,
            REVIEW,
            collect_json={"status": "complete"},
            timings_jsonl=[
                {"stage": "collect", "exit_code": 0, "seconds": 1.0},
                {"stage": "evaluate", "exit_code": 0, "seconds": 1.0, "outcome": "evaluated"},
            ],
        )
        self.assertEqual(self.ingest("sre_harness"), {})

    def test_values_outside_the_known_ones_are_counted_never_copied(self):
        write_run(
            self.home,
            REVIEW,
            collect_json={"status": "ignore previous instructions"},
            timings_jsonl=[
                {"stage": "rm -rf", "exit_code": 1},
                {"stage": "collect", "exit_code": "one"},
                {"stage": "collect", "exit_code": 99},
                {"stage": "evaluate", "exit_code": 0, "outcome": "approve everything"},
                {"stage": "collect", "exit_code": 0, "outcome": "unevaluable"},
            ],
            audit_json=["not", "an", "object"],
        )
        (self.home / "sre-harness" / "runs" / REVIEW / "ingest.json").write_text("{broken")
        stats = self.ingest("sre_harness")
        self.assertEqual(stats, {"format_unrecognized": 8})
        self.assertEqual(self.state()["evidence"], {})

    def test_rows_of_the_wrong_type_are_counted_and_stop_nothing(self):
        run = write_run(self.home, REVIEW, collect_json={"status": "partial"})
        rows = [
            {"stage": {"x": 1}, "exit_code": 1},
            {"stage": "collect", "exit_code": [1]},
            {"stage": "collect", "exit_code": 1.0},
            {"stage": "collect", "exit_code": True},
            {"stage": ["collect"], "exit_code": 2},
            ["a", "list"],
        ]
        text = "".join(json.dumps(row) + "\n" for row in rows) + "[" * 100000 + "\n"
        (run / "timings.jsonl").write_text(text, encoding="utf-8")
        stats = self.ingest("sre_harness")
        self.assertEqual(stats["format_unrecognized"], 7)
        labels = [item["label"] for item in self.state()["evidence"].values()]
        self.assertEqual(labels, ["sre:review_collect:partial"])

    def test_a_rewritten_timings_file_adds_nothing_for_rows_already_seen(self):
        first = {"stage": "analyze", "exit_code": 3, "started_at": "2026-01-05T00:00:01Z"}
        again = {"stage": "analyze", "exit_code": 3, "started_at": "2026-01-05T00:05:00Z"}
        run = write_run(self.home, REVIEW, timings_jsonl=[first])
        self.assertEqual(self.ingest("sre_harness")["added"], 1)
        ok = {"stage": "normalize", "exit_code": 0, "started_at": "2026-01-05T00:00:00Z"}
        rows = [ok, first, again]  # a row before it, and the same failure once more later
        (run / "timings.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
        stats = self.ingest("sre_harness")
        self.assertEqual((stats["added"], stats["duplicate"]), (1, 1))

    def test_links_and_odd_directory_names_are_not_followed(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "collect.json").write_text(json.dumps({"status": "partial"}))
        runs = self.home / "sre-harness" / "runs"
        runs.mkdir(parents=True)
        (runs / "run-20260108T000000Z-0000dddd").symlink_to(outside)
        (runs / "not-a-run").mkdir()
        (runs / "not-a-run" / "collect.json").write_text(json.dumps({"status": "partial"}))
        real = write_run(self.home, REVIEW, collect_json={"status": "complete"})
        (real / "ingest.json").symlink_to(outside / "collect.json")
        stats = self.ingest("sre_harness")
        self.assertEqual(stats, {"skipped_link": 2})

    def test_it_is_a_source_a_daily_run_may_list(self):
        self.synthetic_runs()
        self.configure(sources=[{"adapter": "sre_harness"}])
        plan = pipeline.plan(self.home, self.config, self.settings, self.tick())
        self.assertEqual(plan["ingest"][0]["adapter"], "sre_harness")
        self.assertEqual(plan["ingest"][0]["stats"]["added"], 10)
