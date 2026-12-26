import copy
import json
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
SCRIPT = SKILL / "scripts" / "freshness.py"
EXAMPLES = SKILL / "examples"
sys.path.insert(0, str(SCRIPT.parent))

from freshness import compare  # noqa: E402

TODAY = date(2026, 1, 10)


def source(revision="1", ok=True, read_from="origin"):
    return {"ok": ok, "revision": revision, "read_from": read_from}


def snapshot(revision="m1", **sources):
    return {"map_revision": revision, "sources": sources}


def context_map(revision="m1", status="approved", **required):
    return {
        "map_revision": revision,
        "status": status,
        "sources": [{"id": k, "required": v} for k, v in required.items()],
    }


def gaps(name="chat", expires_on="2026-01-31"):
    entry = {"id": name, "reason": "no access", "accepted_by": "owner", "expires_on": expires_on}
    return {"gaps": [entry]}


class TestCompare(unittest.TestCase):
    def setUp(self):
        self.map = context_map(adr=True)
        self.old = snapshot(adr=source())

    def test_unchanged(self):
        self.assertEqual(compare(self.map, self.old, self.old)["status"], "UNCHANGED")

    def test_changed(self):
        report = compare(self.map, self.old, snapshot(adr=source("2")))
        self.assertEqual((report["status"], report["changed"]), ("CHANGED", ["adr"]))

    def test_missing_failed_or_malformed_source_is_unknown(self):
        cases = [
            snapshot(),
            snapshot(adr=source(ok=False)),
            snapshot(adr=source(" ")),
            snapshot(adr=source(2)),
        ]
        for current in cases:
            with self.subTest(current=current):
                self.assertEqual(compare(self.map, self.old, current)["status"], "UNKNOWN")

    def test_map_revision_mismatch_is_unknown_until_the_baseline_is_retaken(self):
        new_map = context_map("m2", adr=True)
        current = snapshot("m2", adr=source())
        report = compare(new_map, self.old, current)
        self.assertEqual((report["status"], report["unknown"]), ("UNKNOWN", ["map_revision"]))
        retaken = dict(self.old, map_revision="m2")
        self.assertEqual(compare(new_map, retaken, current)["status"], "UNCHANGED")

    def test_unapproved_map_is_unknown(self):
        for status in ("proposed", "Approved", "", None, True):
            with self.subTest(status=status):
                report = compare(dict(self.map, status=status), self.old, self.old)
                self.assertEqual((report["status"], report["unknown"]), ("UNKNOWN", ["map_status"]))
        without_status = {k: v for k, v in self.map.items() if k != "status"}
        self.assertEqual(compare(without_status, self.old, self.old)["unknown"], ["map_status"])

    def test_unapproved_map_still_reports_what_changed(self):
        report = compare(dict(self.map, status="proposed"), self.old, snapshot(adr=source("2")))
        self.assertEqual((report["status"], report["changed"]), ("UNKNOWN", ["adr"]))

    def test_optional_change_is_reported_without_changing_the_status(self):
        optional = context_map(adr=True, note=False)
        old = snapshot(adr=source(), note=dict(source(), retrieved_at="a"))
        report = compare(
            optional, old, snapshot(adr=source(), note=dict(source("2"), retrieved_at="b"))
        )
        self.assertEqual((report["status"], report["optional_changed"]), ("UNCHANGED", ["note"]))
        same = snapshot(adr=source(), note=dict(source(), retrieved_at="b"))
        self.assertEqual(compare(optional, old, same)["optional_changed"], [])

    def test_new_unmapped_source_needs_evaluation(self):
        current = snapshot(adr=source(), ticket=source())
        report = compare(self.map, self.old, current)
        self.assertEqual((report["status"], report["unmapped"]), ("CHANGED", ["ticket"]))
        self.assertEqual(compare(self.map, current, current)["status"], "UNCHANGED")
        unreadable = snapshot(adr=source(), ticket=source(None, ok=False))
        self.assertEqual(compare(self.map, self.old, unreadable)["unmapped"], ["ticket"])

    def test_invalid_map_is_rejected(self):
        bad = [
            dict(self.map, sources=[{"id": "adr", "required": "false"}]),
            dict(self.map, sources=[{"id": "adr", "required": True}] * 2),
            context_map(adr=False),
        ]
        for invalid in bad:
            with self.subTest(map=invalid), self.assertRaises(ValueError):
                compare(invalid, self.old, self.old)


class TestUnconfirmedCopies(unittest.TestCase):
    """A local copy that was not checked against its origin may be old."""

    def setUp(self):
        self.map = context_map(adr=True, spec=True)
        self.fresh = snapshot(adr=source(), spec=source())
        self.copied = snapshot(adr=source(), spec=source(read_from="copy"))

    def test_old_copy_does_not_pass_as_a_readable_source(self):
        pairs = [
            (self.fresh, self.copied),
            (self.copied, self.fresh),
            (self.copied, self.copied),
        ]
        for baseline, current in pairs:
            with self.subTest(baseline=baseline, current=current):
                report = compare(self.map, baseline, current)
                self.assertEqual((report["status"], report["unknown"]), ("UNKNOWN", ["spec"]))
                self.assertEqual(report["unconfirmed_copies"], ["spec"])

    def test_source_that_does_not_say_where_it_was_read_is_not_trusted(self):
        for read_from in (None, "", "local", True):
            with self.subTest(read_from=read_from):
                current = snapshot(adr=source(), spec=source(read_from=read_from))
                self.assertEqual(compare(self.map, self.fresh, current)["unknown"], ["spec"])
        silent = snapshot(adr=source(), spec={"ok": True, "revision": "1"})
        self.assertEqual(compare(self.map, self.fresh, silent)["unknown"], ["spec"])

    def test_person_can_accept_a_copy_until_the_origin_is_read(self):
        accepted = gaps("spec")
        report = compare(self.map, self.copied, self.copied, accepted, today=TODAY)
        self.assertEqual((report["status"], report["accepted_gaps"]), ("UNCHANGED", ["spec"]))
        report = compare(self.map, self.copied, self.fresh, accepted, today=TODAY)
        self.assertEqual((report["status"], report["newly_readable"]), ("CHANGED", ["spec"]))

    def test_changed_accepted_copy_needs_evaluation(self):
        newer = snapshot(adr=source(), spec=source("2", read_from="copy"))
        report = compare(self.map, self.copied, newer, gaps("spec"), today=TODAY)
        self.assertEqual((report["status"], report["changed"]), ("CHANGED", ["spec"]))

    def test_optional_and_unmapped_copies_are_reported(self):
        optional = context_map(adr=True, spec=False)
        report = compare(optional, self.fresh, self.copied)
        self.assertEqual((report["status"], report["optional_changed"]), ("UNCHANGED", ["spec"]))
        self.assertEqual(report["unconfirmed_copies"], ["spec"])
        newer = snapshot(adr=source(), spec=source("2", read_from="copy"))
        self.assertEqual(compare(optional, self.copied, newer)["optional_changed"], ["spec"])
        report = compare(context_map(adr=True), self.copied, newer)
        self.assertEqual((report["status"], report["unmapped"]), ("CHANGED", ["spec"]))


class TestAcceptedGaps(unittest.TestCase):
    def setUp(self):
        self.map = context_map(adr=True, chat=True)
        self.old = snapshot(adr=source(), chat=source(None, ok=False))

    def check(self, current, accepted=None, baseline=None):
        return compare(self.map, baseline or self.old, current, accepted, today=TODAY)

    def test_accepted_gap_separates_changed_from_unchanged(self):
        changed = snapshot(adr=source("2"), chat=source(None, ok=False))
        self.assertEqual(self.check(self.old)["status"], "UNKNOWN")
        self.assertEqual(self.check(changed)["status"], "UNKNOWN")
        report = self.check(self.old, gaps())
        self.assertEqual((report["status"], report["accepted_gaps"]), ("UNCHANGED", ["chat"]))
        self.assertEqual(self.check(changed, gaps())["status"], "CHANGED")

    def test_gap_does_not_cover_a_source_that_was_readable_at_the_baseline(self):
        baseline = snapshot(adr=source(), chat=source())
        report = self.check(self.old, gaps(), baseline)
        self.assertEqual((report["status"], report["unknown"]), ("UNKNOWN", ["chat"]))

    def test_gap_is_valid_through_its_last_day(self):
        self.assertEqual(self.check(self.old, gaps(expires_on="2026-01-10"))["status"], "UNCHANGED")
        report = self.check(self.old, gaps(expires_on="2026-01-09"))
        self.assertEqual((report["status"], report["expired_gaps"]), ("UNKNOWN", ["chat"]))

    def test_gap_that_became_readable_needs_evaluation(self):
        report = self.check(snapshot(adr=source(), chat=source()), gaps())
        self.assertEqual((report["status"], report["newly_readable"]), ("CHANGED", ["chat"]))

    def test_accepting_every_source_is_not_a_pass(self):
        nothing = snapshot(adr=source(None, ok=False), chat=source(None, ok=False))
        both = {"gaps": gaps("adr")["gaps"] + gaps("chat")["gaps"]}
        report = self.check(nothing, both, nothing)
        self.assertEqual(
            (report["status"], report["unknown"]), ("UNKNOWN", ["no_comparable_source"])
        )

    def test_incomplete_or_misdirected_gap_is_rejected(self):
        no_reason = gaps()
        no_reason["gaps"][0]["reason"] = ""
        for invalid in (no_reason, gaps("other"), gaps(expires_on="soon"), {"gaps": [gaps()] * 2}):
            with self.subTest(gaps=invalid), self.assertRaises(ValueError):
                self.check(self.old, invalid)


def run(*paths):
    result = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *map(str, paths)], capture_output=True, text=True
    )
    return result.returncode, json.loads(result.stdout)


def documented(skill, heading):
    """Return the JSON block that a SKILL.md tells the agent to write."""
    body = (SKILL.parent / skill / "SKILL.md").read_text(encoding="utf-8")
    return json.loads(re.search(rf"## {re.escape(heading)}.*?```json\n(.*?)```", body, re.S)[1])


class TestFiles(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.dir = Path(temporary.name)

    def write(self, name, content):
        path = self.dir / name
        path.write_text(content if isinstance(content, str) else json.dumps(content), "utf-8")
        return path

    def test_examples(self):
        files = [EXAMPLES / n for n in ("context-map.json", "baseline.json", "baseline.json")]
        accepted = ("--accepted-gaps", EXAMPLES / "accepted-gaps.json")
        self.assertEqual(run(*files)[0], 2)
        self.assertEqual(run(*files, *accepted)[0], 0)
        current = json.loads(files[1].read_text(encoding="utf-8"))
        current["sources"]["adr"]["revision"] = "changed"
        self.assertEqual(run(*files[:2], self.write("current.json", current), *accepted)[0], 1)

    def test_documented_formats_work_as_written(self):
        written_map = documented("create-context-skill", "context-map.json の形")
        written = documented("collect-context", "snapshot.json の形")
        map_path, base = self.write("map.json", written_map), self.write("base.json", written)
        self.assertEqual(run(map_path, base, base)[0], 0)

        gap = documented("collect-context", "accepted-gaps.json の形")
        with_gap, partial = copy.deepcopy(written_map), copy.deepcopy(written)
        with_gap["sources"].append(dict(with_gap["sources"][0], id=gap["gaps"][0]["id"]))
        partial["sources"][gap["gaps"][0]["id"]] = {"ok": False, "revision": None}
        paths = self.write("map2.json", with_gap), self.write("p.json", partial)
        gap_path = self.write("gaps.json", gap)
        self.assertEqual(run(paths[0], paths[1], paths[1])[0], 2)
        self.assertEqual(run(paths[0], paths[1], paths[1], "--accepted-gaps", gap_path)[0], 0)

    def test_unapproved_map_file_exits_with_unknown(self):
        proposed = json.loads((EXAMPLES / "context-map.json").read_text(encoding="utf-8"))
        proposed["status"] = "proposed"
        base = EXAMPLES / "baseline.json"
        accepted = ("--accepted-gaps", EXAMPLES / "accepted-gaps.json")
        code, report = run(self.write("map.json", proposed), base, base, *accepted)
        self.assertEqual((code, report["unknown"]), (2, ["map_status"]))

    def test_broken_file_is_unknown_and_named(self):
        good = EXAMPLES / "context-map.json"
        for name, path in (
            ("broken.json", self.write("broken.json", "{bad")),
            ("absent.json", self.dir / "absent.json"),
        ):
            with self.subTest(file=name):
                code, report = run(good, EXAMPLES / "baseline.json", path)
                self.assertEqual((code, report["status"]), (2, "UNKNOWN"))
                self.assertIn(name, report["error"])


if __name__ == "__main__":
    unittest.main()
