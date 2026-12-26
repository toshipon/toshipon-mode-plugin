#!/usr/bin/env python3
"""Compare the source revisions of two snapshots offline; no network or LLM.

Exit code: 0 = UNCHANGED, 1 = CHANGED (evaluate the listed sources), 2 = UNKNOWN (stop).
"""

import argparse
import json
import sys
from datetime import date


def text(value):
    return isinstance(value, str) and bool(value.strip())


def state(snapshot, key):
    """Return (confirmed, revision). Only a revision read from the origin is confirmed.

    A copy that was not checked against its origin may be old, so it is not confirmed.
    An entry that does not say where it was read counts as such a copy.
    """
    entry = snapshot.get("sources", {}).get(key)
    if isinstance(entry, dict) and entry.get("ok") is True and text(entry.get("revision")):
        return entry.get("read_from") == "origin", entry["revision"]
    return False, None


def load_gaps(accepted_gaps, required):
    gaps = {}
    for gap in accepted_gaps["gaps"]:
        if not all(text(gap.get(k)) for k in ("id", "reason", "accepted_by", "expires_on")):
            raise ValueError("each gap needs id, reason, accepted_by and expires_on")
        if gap["id"] not in required or gap["id"] in gaps:
            raise ValueError(f"gap must name one required source once: {gap['id']}")
        gaps[gap["id"]] = date.fromisoformat(gap["expires_on"])
    return gaps


def compare(context_map, baseline, current, accepted_gaps=None, today=None):
    today = today or date.today()
    sources = context_map["sources"]
    ids = [s["id"] for s in sources]
    if not all(text(i) for i in ids) or len(ids) != len(set(ids)):
        raise ValueError("source IDs must be nonempty and unique")
    if any(not isinstance(s["required"], bool) for s in sources):
        raise ValueError("required must be true or false")
    required = {s["id"] for s in sources if s["required"]}
    if not required:
        raise ValueError("the map needs at least one required source")
    gaps = load_gaps(accepted_gaps, required) if accepted_gaps is not None else {}

    changed, unknown, accepted, expired, newly_readable = [], [], [], [], []
    for key in sorted(required):
        (old_ok, old), (new_ok, new) = state(baseline, key), state(current, key)
        if old_ok and new_ok:
            if old != new:
                changed.append(key)
        elif old_ok or key not in gaps:
            # A gap only covers a source that was already unreadable at the baseline.
            unknown.append(key)
        elif gaps[key] < today:
            expired.append(key)
            unknown.append(key)
        elif new_ok:
            newly_readable.append(key)
        elif old and new and old != new:
            changed.append(key)
        else:
            accepted.append(key)
    if not any(state(baseline, k)[0] and state(current, k)[0] for k in required):
        unknown.append("no_comparable_source")
    revision = context_map.get("map_revision")
    if not text(revision) or any(s.get("map_revision") != revision for s in (baseline, current)):
        unknown.append("map_revision")
    if context_map.get("status") != "approved":
        unknown.append("map_status")

    def moved(keys):
        return sorted(k for k in keys if state(baseline, k) != state(current, k))

    # A new source counts even when it could not be read, so that it is not lost silently.
    before, after = set(baseline.get("sources", {})), set(current.get("sources", {}))
    copies = {
        k
        for s in (baseline, current)
        for k in s.get("sources", {})
        if state(s, k)[1] and not state(s, k)[0]
    }
    unmapped = sorted(((before ^ after) | set(moved(before & after))) - set(ids))
    if unknown:
        status = "UNKNOWN"
    elif changed or newly_readable or unmapped:
        status = "CHANGED"
    else:
        status = "UNCHANGED"
    return {
        "status": status,
        "changed": changed,
        "newly_readable": newly_readable,
        "unmapped": unmapped,
        "optional_changed": moved(set(ids) - required),
        "unknown": unknown,
        "expired_gaps": expired,
        "accepted_gaps": accepted,
        "unconfirmed_copies": sorted(copies),
    }


def load(path):
    with open(path, encoding="utf-8") as f:
        try:
            return json.load(f)
        except ValueError as e:
            raise ValueError(f"{path}: {e}") from e


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("map", "baseline", "current"):
        parser.add_argument(name)
    parser.add_argument("--accepted-gaps", help="JSON file with the gaps a person accepted")
    args = parser.parse_args()
    try:
        gaps = load(args.accepted_gaps) if args.accepted_gaps else None
        report = compare(load(args.map), load(args.baseline), load(args.current), gaps)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        error = f"{type(e).__name__}: {e}"
        report = {"status": "UNKNOWN", "unknown": ["invalid_input"], "error": error}
    print(json.dumps(report, ensure_ascii=False))
    return {"UNCHANGED": 0, "CHANGED": 1, "UNKNOWN": 2}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
