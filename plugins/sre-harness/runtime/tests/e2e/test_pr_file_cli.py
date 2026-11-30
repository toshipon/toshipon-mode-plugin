"""`--pr-file` through the stages: the same synthetic pull requests, read once as GitHub
responses and once as a pr-input file, give the same lessons, the same evaluation forecast and
the same spec findings. No process is started for the file but git on a local repository."""

import json

from examples.synthetic.github_responses import SPLIT_T1, evaluation_scenario
from examples.synthetic.spec_repo import build_parallel
from tests.helpers import collect_fixture, read_jsonl, run_cli, run_dir
from tests.prfile_helpers import pr_input, write_pr_input
from tests.spec_helpers import REPO_ARGS, extracted, read

PERIOD = ["--since", "2026-01-01T00:00:00Z", "--until", "2026-02-28T00:00:00Z"]


def _through_split(env, run_id):
    code, normalized = run_cli(["review", "normalize", "--run", run_id], env)
    assert code == 0 and normalized["rejected"] == 0
    code, analyzed = run_cli(["review", "analyze", "--run", run_id, "--backend", "stub"], env)
    assert code == 0, analyzed
    code, split = run_cli(["review", "split", "--run", run_id, "--t1", SPLIT_T1], env)
    assert code == 0
    lessons = read_jsonl(run_dir(env, run_id) / "lessons.jsonl")
    said = sorted((lesson["problem"], lesson["confidence"]) for lesson in lessons)
    return said, analyzed["fix"], split["evaluation_forecast"], split["generation_prs"]


def test_review_learning_gives_the_same_lessons_from_a_pr_file(tmp_path, home, clock):
    fixture = evaluation_scenario()
    code, github = collect_fixture(fixture.write(tmp_path / "fx"), home, period=PERIOD)
    assert code == 0
    path = write_pr_input(tmp_path / "prs.json", pr_input(fixture))
    argv = ["review", "collect", "--repo", "example-org/demo", *PERIOD, "--pr-file", str(path)]
    code, neutral = run_cli(argv, home)
    assert code == 0, neutral
    assert neutral["pulls"] == github["pulls"] > 0
    from_github = _through_split(home, github["run_id"])
    from_file = _through_split(home, neutral["run_id"])
    assert from_file == from_github
    assert from_file[0] and from_file[2]["prs_with_hunks"] == 3


def test_spec_analyze_reads_the_open_pull_requests_from_a_pr_file(tmp_path, home):
    scenario = build_parallel(tmp_path / "parallel")
    value = {
        "schema_version": 1,
        "repo": REPO_ARGS[1],
        "default_branch": "main",
        "pull_requests": [
            {
                "number": number,
                "title": scenario.titles[number],
                "state": "open",
                "created_at": "2026-01-10T00:00:00Z",
                "base": {"ref": "main", "sha": scenario.main_sha},
                "head": {"sha": head},
            }
            for number, head in sorted(scenario.heads.items())
        ],
    }
    path = write_pr_input(tmp_path / "prs.json", value)
    found = {}
    for name, source in (
        ("github", ["--fixture", str(scenario.fixture)]),
        ("file", ["--pr-file", str(path)]),
    ):
        run_id = extracted(home, scenario)
        argv = ["spec", "analyze", "--run", run_id, "--prs", "open", *REPO_ARGS, *source]
        code, summary = run_cli([*argv, "--git-source", str(scenario.source)], home)
        assert code == 0, summary
        findings = read(home, run_id, "findings.json")["findings"]
        found[name] = sorted(
            json.dumps([item["kind"], item["prs"], item["severity"]]) for item in findings
        )
    assert found["file"] == found["github"] and len(found["file"]) > 0


def test_spec_analyze_with_a_pr_file_needs_a_git_source(tmp_path, home):
    path = write_pr_input(
        tmp_path / "prs.json", {"schema_version": 1, "repo": REPO_ARGS[1], "pull_requests": []}
    )
    argv = ["spec", "analyze", "--run", "run-20260115T000000Z-0000abcd", "--prs", "open"]
    code, _ = run_cli([*argv, *REPO_ARGS, "--pr-file", str(path)], home)
    assert code == 2


def test_spec_ingest_reads_a_manifest_pull_request_from_a_pr_file(tmp_path, home):
    from examples.synthetic import spec_scenarios
    from tests.helpers import read_jsonl as rows

    manifest = spec_scenarios.write_workspace(tmp_path / "ws", github=True)
    value = {
        "schema_version": 1,
        "repo": spec_scenarios.REPO,
        "pull_requests": [
            {
                "number": spec_scenarios.PULL,
                "title": "保持期間を 14 日にする",
                "body": "## 背景\n\n監査の再生に 10 日かかる。",
                "state": "open",
                "created_at": "2026-01-10T00:00:00Z",
                "base": {"sha": "2" * 40},
                "head": {"sha": spec_scenarios.PULL_HEAD},
                "comments": [{"id": 1, "author": "alice", "body": "賛成です。"}],
            }
        ],
    }
    path = write_pr_input(tmp_path / "prs.json", value)
    code, summary = run_cli(
        ["spec", "ingest", "--manifest", str(manifest), "--pr-file", str(path)], home
    )
    assert code in (0, 1), summary  # the workspace lists one absent file on purpose
    documents = rows(run_dir(home, summary["run_id"]) / "documents.jsonl")
    from_pr = [d for d in documents if d["kind"].startswith("github_")]
    assert {d["kind"] for d in from_pr} == {"github_pr", "github_issue_comment"}
    wanted = f"pr-file:{spec_scenarios.REPO}#{spec_scenarios.PULL}"
    assert {d["provenance"]["source_id"] for d in from_pr} == {wanted}
    code, _ = run_cli(
        [
            "spec",
            "ingest",
            "--manifest",
            str(manifest),
            "--pr-file",
            str(path),
            "--host",
            "h.invalid",
        ],
        home,
    )
    assert code == 2


def test_spec_analyze_refuses_a_host_with_a_pr_file(tmp_path, home):
    path = write_pr_input(
        tmp_path / "prs.json", {"schema_version": 1, "repo": REPO_ARGS[1], "pull_requests": []}
    )
    argv = ["spec", "analyze", "--run", "run-20260115T000000Z-0000abcd", "--prs", "open"]
    argv += [*REPO_ARGS, "--pr-file", str(path), "--git-source", str(tmp_path)]
    assert run_cli([*argv, "--host", "ghe.example.invalid"], home)[0] == 2
