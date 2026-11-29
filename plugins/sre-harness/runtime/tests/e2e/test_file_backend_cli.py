"""`--backend file` through the CLI: the stage stops with its request, the calling session
writes the answer, the same command then runs to the end. Here the "session" is the test, and
it answers with the stub's rules, so the result can be compared with a stub run. No process
starts and nothing is sent."""

import json

from examples.synthetic.github_responses import review_learning_scenario
from sre_harness import guard, llm, records
from sre_harness.review import analyze as analyze_stage
from sre_harness.spec import extract as extract_stage
from tests.helpers import prepared_run, prompt_parts, read_jsonl, run_cli, run_dir
from tests.spec_helpers import ingested


def _answer_pending(directory, answers, rule):
    """Write the answer of every request the run still owes, as the calling session would."""
    written = 0
    for path in sorted((directory / llm.REQUESTS_DIR).glob("*.json")):
        request = json.loads(path.read_text(encoding="utf-8"))
        answer = answers / request["answer_file"]
        if not answer.exists():
            output = rule(prompt_parts(request["prompt"])[1])
            assert records.violations(request["schema_name"], output) == []
            answer.write_text(json.dumps(output, ensure_ascii=False), encoding="utf-8")
            written += 1
    return written


def _until_done(argv, home, directory, answers, rule, limit=20):
    """Run, answer, run again. Returns (exit code, summary, runs that stopped for an answer)."""
    for stopped in range(limit):
        code, summary = run_cli(argv, home)
        if code != 1 or not _answer_pending(directory, answers, rule):
            return code, summary, stopped
    raise AssertionError("the stage kept asking")


def test_review_analyze_takes_its_answers_from_files(tmp_path, home, clock, monkeypatch, capsys):
    def refuse(*args, **kwargs):
        raise AssertionError("the file backend must not start a process")

    run_id = prepared_run(tmp_path, home, review_learning_scenario(injection=True))
    monkeypatch.setattr(guard, "_run", refuse)
    answers = tmp_path / "answers"
    answers.mkdir()
    argv = ["review", "analyze", "--run", run_id, "--backend", "file", "--answers", str(answers)]
    directory = run_dir(home, run_id)

    code, summary = run_cli(argv, home)
    assert code == 1 and summary is None
    stderr = capsys.readouterr().err
    assert "answer is not in --answers yet" in stderr and str(answers) in stderr
    assert not (directory / "lessons.jsonl").exists()  # nothing half-written

    code, analyzed, stopped = _until_done(
        argv, home, directory, answers, analyze_stage.stub_analysis
    )
    assert code == 0 and stopped >= 1
    assert analyzed["lessons"] == 6 and analyzed["rejected"] == 0  # what the stub run gives
    lessons = read_jsonl(directory / "lessons.jsonl")
    assert {lesson["generated_by"]["backend"] for lesson in lessons} == {"file"}
    for lesson in lessons:
        assert records.violations("review-lesson", lesson) == []
    calls = read_jsonl(directory / llm.CALLS_FILE)
    assert calls and {row["backend"] for row in calls} == {"file"}
    assert llm.spent_usd(directory) == 0


def test_an_answer_with_a_quote_that_is_not_in_the_thread_is_rejected_like_claudes(
    tmp_path, home, clock
):
    run_id = prepared_run(tmp_path, home, review_learning_scenario())
    answers = tmp_path / "answers"
    answers.mkdir()
    argv = ["review", "analyze", "--run", run_id, "--backend", "file", "--answers", str(answers)]
    directory = run_dir(home, run_id)

    def invented(data):
        output = analyze_stage.stub_analysis(data)
        for lesson in output["lessons"]:
            for quote in lesson["quotes"]:
                quote["text"] = "a sentence nobody wrote in this thread"
        return output

    code, _, _ = _until_done(argv, home, directory, answers, invented)
    assert code == 1  # the stage's own checks: every lesson failed them
    rejected = read_jsonl(directory / "rejected-lessons.jsonl")
    assert rejected and all("quote" in " ".join(row["reasons"]) for row in rejected)
    assert not (directory / "lessons.jsonl").exists() or not read_jsonl(directory / "lessons.jsonl")


def test_spec_extract_takes_its_answers_from_files(tmp_path, home):
    from examples.synthetic import spec_scenarios

    manifest = spec_scenarios.write_workspace(tmp_path / "ws")
    run_id = ingested(home, manifest)
    answers = tmp_path / "answers"
    answers.mkdir()
    argv = ["spec", "extract", "--run", run_id, "--backend", "file", "--answers", str(answers)]
    directory = run_dir(home, run_id)
    code, summary, stopped = _until_done(argv, home, directory, answers, extract_stage.stub_extract)
    assert code == 0 and stopped >= 1, summary
    stub_code, stub_summary = run_cli(
        ["spec", "extract", "--run", run_id, "--backend", "stub"], home
    )
    assert stub_code == 0
    assert {k: v for k, v in summary.items() if k != "backend"} == {
        k: v for k, v in stub_summary.items() if k != "backend"
    }


def test_file_without_answers_and_answers_without_file_are_input_errors(tmp_path, home, clock):
    run_id = prepared_run(tmp_path, home, review_learning_scenario())
    base = ["review", "analyze", "--run", run_id, "--backend"]
    assert run_cli([*base, "file"], home)[0] == 2
    assert run_cli([*base, "stub", "--answers", str(tmp_path)], home)[0] == 2


def test_a_refused_shape_in_a_document_is_located_on_stderr(tmp_path, home, capsys):
    from examples.synthetic import spec_scenarios

    manifest = spec_scenarios.write_workspace(tmp_path / "ws")
    run_id = ingested(home, manifest)
    directory = run_dir(home, run_id)
    rows = read_jsonl(directory / "documents.jsonl")
    shaped = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"
    rows[0]["sections"][-1]["text"] += f"\n鍵の例:\n{shaped}"
    records.write_jsonl(directory / "documents.jsonl", rows)
    line = rows[0]["sections"][-1]["text"].count("\n") + 1
    capsys.readouterr()
    code, _ = run_cli(["spec", "extract", "--run", run_id, "--backend", "stub"], home)
    assert code == 3
    stderr = capsys.readouterr().err
    assert (
        f"private_key at DATA.documents[0].sections[{len(rows[0]['sections']) - 1}].text" in stderr
    )
    assert f"line {line} (ref " in stderr and "BEGIN" not in stderr


# Stages with several calls -------------------------------------------------------------------


def _answer_by_stage(directory, answers, rules):
    written = 0
    for path in sorted((directory / llm.REQUESTS_DIR).glob("*.json")):
        request = json.loads(path.read_text(encoding="utf-8"))
        answer = answers / request["answer_file"]
        if not answer.exists():
            output = rules[request["stage"]](prompt_parts(request["prompt"])[1])
            answer.write_text(json.dumps(output, ensure_ascii=False), encoding="utf-8")
            written += 1
    return written


def _run_to_the_end(argv, home, directory, answers, rules, limit=40):
    for _ in range(limit):
        code, summary = run_cli(argv, home)
        if code != 1 or not _answer_by_stage(directory, answers, rules):
            return code, summary
    raise AssertionError("the stage kept asking")


def test_every_review_stage_runs_to_its_end_on_file_answers(tmp_path, home, clock):
    """generate asks once per lesson and evaluate once per rule and batch: each must be able
    to stop for an answer and start again, and the ledger holds one row per call."""
    from examples.synthetic.github_responses import SPLIT_T1, evaluation_scenario
    from sre_harness.review import classify as classify_stage
    from sre_harness.review import evaluate as evaluate_stage
    from sre_harness.review import generate as generate_stage

    rules = {
        "analyze": analyze_stage.stub_analysis,
        "classify": classify_stage.stub_conflicts,
        "generate": generate_stage.stub_candidate,
        "evaluate": evaluate_stage.stub_judge,
    }
    run_id = prepared_run(tmp_path, home, evaluation_scenario())
    directory = run_dir(home, run_id)
    answers = tmp_path / "answers"
    answers.mkdir()
    existing = tmp_path / "rules"
    existing.mkdir()
    (existing / "http.md").write_text("- Every outbound HTTP client call must set a timeout.\n")
    code, split = run_cli(["review", "split", "--run", run_id, "--t1", SPLIT_T1], home)
    assert code == 0
    file = ["--run", run_id, "--backend", "file", "--answers", str(answers)]
    held = ["--split", split["split"]]
    for stage, extra in (
        ("analyze", held),
        ("classify", ["--existing-rules", str(existing)]),
        ("generate", held),
        ("evaluate", held),
    ):
        code, summary = _run_to_the_end(
            ["review", stage, *file, *extra], home, directory, answers, rules
        )
        assert code == 0, (stage, summary)
    generated = json.loads((directory / "generate.json").read_text())
    assert generated["candidates"] >= 2 and generated["failed"] == 0
    rows = read_jsonl(directory / llm.CALLS_FILE)
    asked = [(row["stage"], row["prompt_sha256"]) for row in rows]
    assert len(asked) == len(set(asked)), "an answer read again was recorded again"
    assert [stage for stage, _ in asked].count("generate") == generated["lessons"]


def test_spec_analyze_leaves_no_trace_while_an_answer_is_owed(tmp_path, home):
    from examples.synthetic.spec_repo import build_parallel
    from sre_harness.spec import analyze as spec_analyze
    from tests.spec_helpers import REPO_ARGS, extracted

    scenario = build_parallel(tmp_path / "parallel")
    run_id = extracted(home, scenario)
    directory = run_dir(home, run_id)
    answers = tmp_path / "answers"
    answers.mkdir()
    argv = ["spec", "analyze", "--run", run_id, "--prs", "open", *REPO_ARGS]
    argv += ["--fixture", str(scenario.fixture), "--git-source", str(scenario.source)]
    argv += ["--backend", "file", "--answers", str(answers)]
    code, _ = run_cli(argv, home)
    assert code == 1
    assert not (directory / "trace.json").exists() and not (directory / "findings.json").exists()

    def rule(data):
        stub = spec_analyze._stub_links if data["documents"] else spec_analyze._stub_explain
        return stub(data)

    code, summary = _run_to_the_end(argv, home, directory, answers, {"analyze": rule})
    assert code == 0, summary
    assert (directory / "trace.json").is_file() and (directory / "findings.json").is_file()


def test_answers_without_a_backend_are_an_input_error(tmp_path, home):
    argv = ["spec", "analyze", "--run", "run-20260115T000000Z-0000abcd", "--prs", "open"]
    argv += [
        "--repo",
        "example-org/demo",
        "--fixture",
        str(tmp_path),
        "--git-source",
        str(tmp_path),
    ]
    assert run_cli([*argv, "--answers", str(tmp_path)], home)[0] == 2
