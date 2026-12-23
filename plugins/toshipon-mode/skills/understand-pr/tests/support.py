"""A two-commit repository, the bundle collect would write for it, and an analysis that passes."""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime"))

from understand_pr import cli  # noqa: E402

ADR = """# ADR 0001: Longer timeout

Status: proposed.

The upstream answers within 45 seconds at peak, so a timeout of 30 seconds fails requests.
"""


def git(repo, *args):
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.com",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.com",
    )
    return subprocess.run(
        ["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


def build_repo(repo: Path) -> dict:
    git(repo, "init", "-q", "-b", "main")
    (repo / "app").mkdir()
    (repo / "app" / "config.py").write_text("TIMEOUT = 30\nRETRIES = 3\n", encoding="utf-8")
    (repo / "app" / "old.py").write_text("print('old')\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "app" / "config.py").write_text("TIMEOUT = 60\nRETRIES = 3\n", encoding="utf-8")
    (repo / "app" / "old.py").unlink()
    (repo / "docs" / "adr").mkdir(parents=True)
    (repo / "docs" / "adr" / "0001-longer-timeout.md").write_text(ADR, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "head")
    head = git(repo, "rev-parse", "HEAD")
    return {"base": base, "head": head}


def bundle_for(shas: dict) -> dict:
    return {
        "schema": "understand-pr/bundle@1",
        "repo": "example/tidepool",
        "number": 7,
        "url": "https://github.com/example/tidepool/pull/7",
        "title": "Raise the upstream timeout",
        "body": "Raise TIMEOUT to 60 seconds. go test ./... ok",
        "state": "OPEN",
        "author": "someone",
        "base": {"ref": "main", "sha": shas["base"]},
        "head": {"ref": "longer-timeout", "sha": shas["head"]},
        "files": [
            {"path": "app/config.py", "additions": 1, "deletions": 1, "status": "M"},
            {"path": "app/old.py", "additions": 0, "deletions": 1, "status": "D"},
            {
                "path": "docs/adr/0001-longer-timeout.md",
                "additions": 5,
                "deletions": 0,
                "status": "A",
            },
        ],
        "commits": [
            {
                "oid": shas["head"],
                "headline": "Raise the timeout",
                "body": "Retrying was rejected: it doubles the load on the supplier.",
            }
        ],
        "comments": [
            {
                "id": 11,
                "kind": "review",
                "author": "reviewer",
                "path": "app/config.py",
                "line": 1,
                "url": "https://github.com/example/tidepool/pull/7#c11",
                "body": "Is 60 seconds enough at month end?",
            }
        ],
        "reviews": [],
        "checks": [
            {
                "name": "test",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "url": "https://github.com/example/tidepool/actions/runs/1",
            }
        ],
        "linked_docs": ["docs/adr/0001-longer-timeout.md"],
        "unavailable": [],
        "collected_at": "2026-12-18T00:00:00+00:00",
    }


def analysis_for(shas: dict) -> dict:
    head_file = {
        "source": "file",
        "side": "head",
        "path": "app/config.py",
        "lines": [1, 1],
        "quote": "TIMEOUT = 60",
    }
    return {
        "schema": "understand-pr/analysis@3",
        "pr": {"repo": "example/tidepool", "number": 7, "head": shas["head"]},
        "summary": {
            "headline": "Orders placed at peak stop failing, but a dead upstream shows later.",
            "about": "Tidepool passes the orders of a shop on to a supplier's server.",
            "problem": "The supplier answers slowly at peak, so Tidepool gave up and lost orders.",
            "change": "Tidepool waits 60 seconds instead of 30 (TIMEOUT in app/config.py).",
            "review_decisions": ["d1"],
        },
        "claims": [
            {
                "id": "c1",
                "status": "fact",
                "text": "The timeout is 60 seconds.",
                "evidence": [
                    head_file,
                    {
                        "source": "file",
                        "side": "base",
                        "path": "app/config.py",
                        "lines": [1, 1],
                        "quote": "TIMEOUT = 30",
                    },
                ],
            },
            {
                "id": "c2",
                "status": "fact",
                "text": "The upstream answers within 45 seconds.",
                "evidence": [
                    {
                        "source": "file",
                        "side": "head",
                        "path": "docs/adr/0001-longer-timeout.md",
                        "lines": [5, 5],
                        "quote": "answers within 45 seconds at peak",
                    }
                ],
            },
            {
                "id": "c3",
                "status": "fact",
                "text": "A reviewer asked about month end.",
                "evidence": [
                    {"source": "comment", "id": 11, "quote": "enough at month end"},
                    {"source": "pr-body", "quote": "Raise TIMEOUT to 60 seconds."},
                    {"source": "check", "name": "test"},
                ],
            },
            {
                "id": "c4",
                "status": "unknown",
                "text": "Month-end latency is not measured.",
                "searched": "ADR, PR body, comments",
                "evidence": [],
            },
        ],
        "risks": [
            {
                "id": "r1",
                "severity": "medium",
                "title": "Slow failures",
                "detail": "Callers wait up to 60 s.",
                "claims": ["c1"],
            }
        ],
        "decisions": [
            {
                "id": "d1",
                "title": "Raise the timeout",
                "chosen": "60 s",
                "why": {
                    "basis": "author",
                    "text": "Peak is 45 s.",
                    "evidence": [
                        {
                            "source": "file",
                            "side": "head",
                            "path": "docs/adr/0001-longer-timeout.md",
                            "lines": [5, 5],
                            "quote": "so a timeout of 30 seconds fails requests",
                        }
                    ],
                },
                "claims": ["c2"],
                "alternatives": [
                    {
                        "basis": "author",
                        "option": "Retry",
                        "tradeoff": "Doubles load",
                        "evidence": [
                            {
                                "source": "commit",
                                "oid": shas["head"],
                                "quote": "Retrying was rejected: it doubles the load",
                            }
                        ],
                    },
                    {
                        "basis": "inference",
                        "option": "Queue the orders",
                        "tradeoff": "The shop learns the result later",
                    },
                ],
            },
            {
                "id": "d2",
                "title": "Drop the old helper",
                "chosen": "Delete it",
                "why": {"basis": "unrecorded", "searched": "ADR, PR body, commits, comments"},
                "alternatives": [
                    {"basis": "unrecorded", "searched": "ADR, PR body, commits, comments"}
                ],
                "claims": [],
            },
        ],
        "diagram": {
            "nodes": [
                {
                    "id": "caller",
                    "label": "Caller",
                    "kind": "actor",
                    "layer": 0,
                    "status": "same",
                    "detail": "Sends requests.",
                    "claims": [],
                },
                {
                    "id": "client",
                    "label": "HTTP client",
                    "kind": "component",
                    "layer": 1,
                    "status": "changed",
                    "detail": "Timeout 60 s.",
                    "claims": ["c1"],
                },
                {
                    "id": "old",
                    "label": "Old helper",
                    "kind": "file",
                    "layer": 1,
                    "status": "removed",
                    "detail": "Deleted.",
                    "claims": [],
                },
                {
                    "id": "upstream",
                    "label": "Upstream",
                    "kind": "external",
                    "layer": 2,
                    "status": "same",
                    "detail": "Answers within 45 s.",
                    "claims": ["c2"],
                },
            ],
            "edges": [
                {"from": "caller", "to": "client", "label": "call", "status": "same"},
                {"from": "client", "to": "upstream", "label": "HTTP", "status": "same"},
                {"from": "caller", "to": "old", "status": "removed"},
            ],
        },
        "scenarios": [
            {
                "id": "s1",
                "title": "Upstream slows down",
                "trigger": "Peak load",
                "before": "Fails at 30 s",
                "after": "Waits up to 60 s",
                "affected": ["client", "upstream"],
                "claims": ["c1", "c2"],
            }
        ],
        "tests": [
            {"id": "t1", "kind": "claimed", "title": "go test", "result": "ok", "claims": ["c3"]},
            {
                "id": "t2",
                "kind": "independent",
                "title": "read config",
                "result": "60",
                "command": "git show HEAD:app/config.py",
                "ran_at": "2026-12-18",
                "claims": ["c1"],
            },
        ],
        "migration": {"forward": "Deploy.", "rollback": "Revert.", "claims": ["c1"]},
        "iac": {"applies": False, "reason": "No infrastructure files."},
        "open_items": [
            {"id": "o1", "title": "Month end", "detail": "Not measured.", "claims": ["c4"]}
        ],
        "checklist": [{"id": "k1", "text": "Check the month-end latency.", "refs": ["c4", "s1"]}],
        "quiz": [
            {
                "id": "q1",
                "kind": "choice",
                "question": "Why 60?",
                "rationale": "Peak 45 s.",
                "claims": ["c2"],
                "choices": [
                    {"text": "Peak is 45 s", "correct": True, "feedback": "Yes."},
                    {"text": "Random", "correct": False, "feedback": "No."},
                ],
            },
            {
                "id": "q2",
                "kind": "explain",
                "question": "Explain the change.",
                "rationale": "Timeout and its reason.",
                "claims": ["c1"],
                "rubric": [{"point": "60 s", "if_missing": "Say the value.", "claims": ["c1"]}],
            },
        ],
        "files": [
            {"path": "app/config.py", "role": "setting", "covered_by": ["c1", "client"]},
            {"path": "app/old.py", "role": "removed helper", "uncovered_reason": "dead code"},
            {"path": "docs/adr/0001-longer-timeout.md", "role": "decision", "covered_by": ["d1"]},
        ],
    }


class RepoCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="understand-pr-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / "tidepool"
        self.repo.mkdir()
        self.shas = build_repo(self.repo)
        self.bundle = bundle_for(self.shas)
        self.analysis = analysis_for(self.shas)

    def read_file(self, sha, path):
        return cli._reader(self.repo)(sha, path)

    def changed(self, mutate):
        analysis = copy.deepcopy(self.analysis)
        mutate(analysis)
        return analysis

    def write_work(self, analysis=None):
        work = self.repo / ".understand-pr" / "pr-7-abc"
        work.mkdir(parents=True, exist_ok=True)
        (work / "bundle.json").write_text(json.dumps(self.bundle), encoding="utf-8")
        (work / "analysis.json").write_text(json.dumps(analysis or self.analysis), encoding="utf-8")
        return work
