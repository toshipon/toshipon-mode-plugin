"""How the runs of sre-harness ended: the exit codes and outcomes its review stages recorded
in `timings.jsonl`, and the status the other stages wrote into the run.

Only a stage name, an exit code, an outcome and a status that are in the tables below become
evidence, as a label such as `sre:review_evaluate:unevaluable`. Nothing else of a run is read
into it: no repository name, no pull request, no reason text, no run id (the task key is a
hash of it). A value outside the tables is counted as `format_unrecognized` and never copied.
The file that holds a run's measured results is not opened: whether they could be measured
at all comes from the `outcome` of the stage's row in `timings.jsonl`.

The run directories are `<state home>/sre-harness/runs/run-.../`, the layout of
`sre_harness.paths`. That plugin is not imported: the two install separately.
"""

import json
import re
from collections import Counter
from pathlib import Path

from ..foundation import Refusal, sha256
from .base import Unrecognized, load_object, read_text, safe_path

NAMESPACE = "sre-harness"
RUN_ID = re.compile(r"run-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}")
DOMAIN = "sre-harness"
TIMINGS = "timings.jsonl"
REVIEW_STAGES = frozenset(
    {"collect", "normalize", "split", "analyze", "classify", "generate", "evaluate"}
)
# Exit codes of the harness: 1 a quality gate or an incomplete result, 2 input, 3 a boundary.
EXIT_CODES = {0: None, 1: "failure", 2: "failure", 3: "failure"}
# What a stage that ended with exit 0 said about its own result (the row's `outcome`).
OUTCOMES = {"evaluate": {"evaluated": None, "unevaluable": "constraint"}}
# file -> (stage, {status: evidence kind, or None when the status is nothing to count}).
STATUS_FILES = {
    "collect.json": ("review_collect", {"complete": None, "partial": "failure"}),
    "ingest.json": ("spec_ingest", {"complete": None, "partial": "failure"}),
    "findings.json": (
        "spec_analyze",
        {"complete": None, "partial": "failure", "stale": "failure"},
    ),
    "audit.json": (
        "spec_audit",
        {
            "passed": None,
            "blocked": "review_finding",
            "failed": "failure",
            "not_assessed": "constraint",
        },
    ),
    "transition-check.json": (
        "iac_validate",
        {"valid": None, "violations": "review_finding", "not_checked": "constraint"},
    ),
    "risk.json": ("iac_risk", {"evaluated": None, "unevaluable": "constraint"}),
}


def _regular(path, stats):
    """True for a file to read; a link is counted and left alone, an absent file is nothing."""
    if path.is_symlink():
        stats["skipped_link"] += 1
        return False
    return path.is_file()


def _statuses(run, limits, stats):
    """(kind, label, file) for each status of the run that says a stage did not end well."""
    for name, (stage, known) in STATUS_FILES.items():
        path = run / name
        if not _regular(path, stats):
            continue
        try:
            status = load_object(path, limits).get("status")
        except Unrecognized:
            stats["format_unrecognized"] += 1
            continue
        except Refusal:
            stats["oversize"] += 1
            continue
        if not isinstance(status, str) or status not in known:
            stats["format_unrecognized"] += 1
        elif known[status]:
            yield known[status], f"sre:{stage}:{status}", name


def _exits(run, limits, stats):
    """(kind, label, row position) for each recorded exit of a review stage that is not 0,
    and for each outcome that says the stage had nothing to measure."""
    path = run / TIMINGS
    if not _regular(path, stats):
        return
    try:
        lines = read_text(path, limits).split("\n")
    except Unrecognized:
        stats["format_unrecognized"] += 1
        return
    except Refusal:
        stats["oversize"] += 1
        return
    for position, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            row = None
        row = row if isinstance(row, dict) else {}
        stage, code = row.get("stage"), row.get("exit_code")
        # Types first: a list is not hashable, and 1.0 or True would pass for the code 1.
        if not isinstance(stage, str) or stage not in REVIEW_STAGES or type(code) is not int:
            stats["format_unrecognized"] += 1
            continue
        if code not in EXIT_CODES:
            stats["format_unrecognized"] += 1
            continue
        # A row is told apart by when its stage started, not by where it sits: the file is
        # rewritten by the harness, and a position would change with it.
        started = row.get("started_at")
        where = f"{TIMINGS}:{started if isinstance(started, str) else position}"
        if EXIT_CODES[code]:
            yield EXIT_CODES[code], f"sre:review_{stage}:exit_{code}", where
        outcome = row.get("outcome")
        if outcome is None:
            continue
        known = OUTCOMES.get(stage, {})
        if not isinstance(outcome, str) or outcome not in known:
            stats["format_unrecognized"] += 1
        elif known[outcome]:
            yield known[outcome], f"sre:review_{stage}:{outcome}", f"{where}:outcome"


def collect(path, context):
    stats = Counter()
    root = safe_path(path) if path else Path(context["home"]) / NAMESPACE
    runs = root / "runs"
    if runs.is_symlink() or not runs.is_dir():
        stats["source_missing"] += 1
        return [], stats
    limits, found = context["limits"], []
    for entry in sorted(runs.iterdir()):
        if not RUN_ID.fullmatch(entry.name):
            continue
        if entry.is_symlink():
            stats["skipped_link"] += 1
        elif entry.is_dir():
            found.append(entry)
    limit = limits["max_files_per_source"]
    stats["deferred_files"] += max(0, len(found) - limit)
    raws = []
    for run in found[-limit:]:  # run ids sort by time: the newest runs are kept
        task = sha256(run.name)[:12]
        for source in (_exits(run, limits, stats), _statuses(run, limits, stats)):
            for kind, label, where in source:
                raws.append(
                    {
                        "kind": kind,
                        "label": label,
                        "task_key": f"sre-run:{task}",
                        "domain_tag": DOMAIN,
                        "unit": sha256(f"{run.name}|{where}")[:16],
                        "locator": f"sre-runs/{task}/{where.split(':')[0]}",  # the file only
                        "classification": "internal",
                    }
                )
    return raws, stats
