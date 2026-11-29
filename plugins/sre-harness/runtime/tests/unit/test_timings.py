"""`timings.jsonl`: every review stage leaves a row with how it ended, also when it stopped on
an error, so that what failed can be counted later without reading the run's content."""

from examples.synthetic.github_responses import evaluation_scenario, review_learning_scenario
from sre_harness import records
from sre_harness.review import evaluate as evaluate_stage
from tests.helpers import generated_run, prepared_run, read_jsonl, run_cli, run_dir


def rows(env, run_id):
    return read_jsonl(run_dir(env, run_id) / evaluate_stage.TIMINGS)


def test_a_stage_that_stops_on_an_error_still_leaves_its_exit_code(tmp_path, home, clock):
    run_id = prepared_run(tmp_path, home, review_learning_scenario())
    # input error: the backend needs its options
    code, _ = run_cli(["review", "analyze", "--run", run_id, "--backend", "claude"], home)
    assert code == 2
    # boundary: a denied term stops before anything is sent
    terms = tmp_path / "deny.txt"
    terms.write_text("timeout\n")
    argv = ["review", "analyze", "--run", run_id, "--backend", "stub"]
    code, _ = run_cli([*argv, "--deny-terms-file", str(terms)], home)
    assert code == 3
    code, _ = run_cli(argv, home)
    assert code == 0
    recorded = [(row["stage"], row["exit_code"]) for row in rows(home, run_id)]
    assert recorded[-3:] == [("analyze", 2), ("analyze", 3), ("analyze", 0)]
    for row in rows(home, run_id):
        assert set(row) <= {"stage", "started_at", "seconds", "exit_code", "outcome"}
        assert "timeout" not in records.canonical(row)  # no message, no text of the run


def test_evaluate_says_whether_it_could_measure(tmp_path, home, clock):
    run_id, split = generated_run(tmp_path, home, evaluation_scenario())
    argv = ["review", "evaluate", "--run", run_id, "--split", split, "--backend", "stub"]
    code, _ = run_cli(argv, home)
    assert code == 0
    last = rows(home, run_id)[-1]
    assert (last["stage"], last["exit_code"], last["outcome"]) == ("evaluate", 0, "unevaluable")
    assert all("outcome" not in row for row in rows(home, run_id)[:-1])


def test_an_error_about_a_run_that_does_not_exist_writes_no_run(home, clock):
    for name in ("run-20260101T000000Z-0000abcd", "../outside"):
        code, _ = run_cli(["review", "normalize", "--run", name], home)
        assert code == 2
    runs = run_dir(home, "x").parent
    assert not runs.exists() or list(runs.iterdir()) == []


def test_a_row_that_cannot_be_written_leaves_the_stage_error_as_it_was(tmp_path, home, clock):
    run_id = prepared_run(tmp_path, home, review_learning_scenario())
    timings = run_dir(home, run_id) / evaluate_stage.TIMINGS
    argv = ["review", "analyze", "--run", run_id, "--backend", "claude"]  # an input error
    timings.write_bytes(b"\xff\xfe not utf-8\n")
    assert run_cli(argv, home)[0] == 2
    timings.unlink()
    timings.mkdir()
    assert run_cli(argv, home)[0] == 2
