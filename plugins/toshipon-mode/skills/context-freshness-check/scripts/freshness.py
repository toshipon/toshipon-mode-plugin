#!/usr/bin/env python3
"""Offline revision comparison; no network or LLM."""
import argparse
import json
import sys

def compare(config, baseline, current):
    ids = [s["id"] for s in config["sources"] if s["required"]]
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("required source IDs must be nonempty and unique")
    changes, unknown = [], []
    for key in sorted(ids):
        a, b = baseline.get("sources", {}).get(key), current.get("sources", {}).get(key)
        if not all(isinstance(x, dict) and x.get("ok") is True and isinstance(x.get("revision"), str) and x["revision"].strip() for x in (a,b)):
            unknown.append(key)
        elif a["revision"] != b["revision"]:
            changes.append(key)
    if not config.get("map_revision") or any(x.get("map_revision") != config["map_revision"] for x in (baseline,current)):
        unknown.append("map_revision")
    return {"status": "UNKNOWN" if unknown else "CHANGED" if changes else "UNCHANGED", "changed": changes, "unknown": unknown}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("config","baseline","current"):
        parser.add_argument(name)
    args = parser.parse_args()
    try:
        def load(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        report = compare(*(load(getattr(args,k)) for k in ("config","baseline","current")))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        report = {"status":"UNKNOWN","changed":[],"unknown":["invalid_input"]}
    print(json.dumps(report, ensure_ascii=False))
    return {"UNCHANGED":0,"CHANGED":1,"UNKNOWN":2}[report["status"]]

if __name__ == "__main__":
    sys.exit(main())
