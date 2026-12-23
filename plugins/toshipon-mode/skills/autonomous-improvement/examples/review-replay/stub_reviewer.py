"""Stands in for the reviewer: it looks only for what its instructions name. Local and free."""

import json
import re
import sys

CHECKS = {
    "SQL injection": r'execute\(f"',
    "errors that are swallowed": r"except Exception:\n\s+return None",
}
instructions, change = sys.argv[-1], sys.stdin.read()
findings = [
    {"severity": "HIGH", "file": re.findall(r"^### (.+)$", change, re.M)[0], "issue": name}
    for name, shape in CHECKS.items()
    if name in instructions and re.search(shape, change)
]
verdict = "Block" if findings else "Approve"
print(json.dumps({"structured_output": {"findings": findings, "verdict": verdict}}))
