"""`--backend file`: the answer comes from a file the calling session wrote. The harness starts
no process, runs the same checks before the prompt is handed over, and holds the answer to the
same schema. `check_sendable` says where a refused shape sits, never what it is."""

import json

import pytest

from sre_harness import guard, llm, paths, records
from sre_harness.errors import BoundaryError, HarnessError, InputError, QualityGateError
from tests.helpers import prompt_parts, read_jsonl

EMPTY = {"lessons": [], "oppositions": []}
SCHEMA = "llm-review-analysis"
# Built at runtime so this file carries no secret-shaped text.
PRIVATE_KEY = "-----BEGIN " + "RSA PRIVATE KEY-----"
URL_PASSWORD = "postgres://app:" + "hunter2hunter2" + "@db.example.invalid/app"


@pytest.fixture
def run(home):
    return paths.create_run(paths.state_root(home))


@pytest.fixture
def answers(tmp_path):
    directory = tmp_path / "answers"
    directory.mkdir()
    return directory


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the file backend must not start a process")

    monkeypatch.setattr(guard, "_run", refuse)


def ask(session, data=None):
    return session.ask("analyze", "Do the thing.", data or {"a": 1}, SCHEMA, stub=None)


def pending(run, answers, data=None):
    """Ask once without an answer; returns (the error, the request the harness wrote)."""
    with pytest.raises(llm.AnswerPending) as waiting:
        ask(llm.Session(run, "file", answers=answers), data)
    (request,) = sorted((run / llm.REQUESTS_DIR).glob("*.json"))
    return waiting.value, json.loads(request.read_text(encoding="utf-8"))


def test_without_an_answer_the_request_is_written_and_the_stage_stops(run, answers):
    error, request = pending(run, answers)
    assert error.exit_code == 1
    assert not isinstance(error, QualityGateError)  # a stage must not record it as a failed call
    assert isinstance(error, HarnessError)
    sha = request["prompt_sha256"]
    assert request["answer_file"] == f"{sha}.json" and request["stage"] == "analyze"
    assert records.sha256(request["prompt"]) == sha
    assert prompt_parts(request["prompt"])[1] == {"a": 1}
    assert request["schema"] == records.schema(SCHEMA) and request["schema_name"] == SCHEMA
    assert str(answers / f"{sha}.json") in str(error)
    assert not (run / llm.CALLS_FILE).exists()  # no call was made


def test_the_request_is_private_and_stays_in_the_run(run, answers):
    pending(run, answers)
    (request,) = (run / llm.REQUESTS_DIR).glob("*.json")
    assert request.stat().st_mode & 0o777 == 0o600
    assert list(answers.iterdir()) == []  # the harness writes nothing next to the answers


def test_an_answer_is_read_recorded_and_held_to_the_schema(run, answers):
    _, request = pending(run, answers)
    path = answers / request["answer_file"]
    path.write_text(json.dumps(EMPTY), encoding="utf-8")
    session = llm.Session(run, "file", answers=answers)
    assert ask(session) == EMPTY
    (row,) = read_jsonl(run / llm.CALLS_FILE)
    assert records.violations("llm-call", row) == []
    assert row["backend"] == "file" and row["status"] == "ok"
    assert row["cost_usd"] == 0 and row["charged_usd"] == 0
    assert row["answer_sha256"] == records.sha256(path.read_bytes())
    assert session.last_call_id == row["id"]


def test_an_answer_that_breaks_the_schema_is_a_quality_failure(run, answers):
    _, request = pending(run, answers)
    (answers / request["answer_file"]).write_text('{"lessons": "all fine"}', encoding="utf-8")
    with pytest.raises(QualityGateError) as refused:
        ask(llm.Session(run, "file", answers=answers))
    assert "file answer" in str(refused.value)


@pytest.mark.parametrize(
    "content", ["not json", "[]", '"text"', "\ud800".encode("utf-8", "surrogatepass")]
)
def test_an_answer_that_is_not_a_json_object_is_an_input_error(run, answers, content):
    _, request = pending(run, answers)
    path = answers / request["answer_file"]
    path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    with pytest.raises(InputError):
        ask(llm.Session(run, "file", answers=answers))


def test_an_oversized_answer_is_refused_unread(run, answers, monkeypatch):
    _, request = pending(run, answers)
    monkeypatch.setattr(llm, "MAX_ANSWER_BYTES", 10)
    (answers / request["answer_file"]).write_text(json.dumps(EMPTY), encoding="utf-8")
    with pytest.raises(InputError) as refused:
        ask(llm.Session(run, "file", answers=answers))
    assert "over 10 bytes" in str(refused.value)


def test_a_symlinked_answer_or_answers_directory_is_refused(run, answers, tmp_path):
    _, request = pending(run, answers)
    real = tmp_path / "elsewhere.json"
    real.write_text(json.dumps(EMPTY), encoding="utf-8")
    (answers / request["answer_file"]).symlink_to(real)
    with pytest.raises(BoundaryError):
        ask(llm.Session(run, "file", answers=answers))
    link = tmp_path / "linked"
    link.symlink_to(answers)
    with pytest.raises(BoundaryError):
        llm.Session(run, "file", answers=link)


def test_file_needs_an_answers_directory_and_only_file_takes_one(run, answers, tmp_path):
    with pytest.raises(InputError):
        llm.Session(run, "file")
    with pytest.raises(InputError):
        llm.Session(run, "file", answers=tmp_path / "missing")
    with pytest.raises(InputError):
        llm.Session(run, "stub", answers=answers)


def test_answers_inside_the_state_root_are_refused(run, home):
    # The run's own llm-requests/ would be read back as answers.
    requests = run / llm.REQUESTS_DIR
    requests.mkdir()
    for inside in (requests, run, paths.state_root(home)):
        with pytest.raises(InputError) as refused:
            llm.Session(run, "file", answers=inside)
        assert "outside the state root" in str(refused.value)


def test_an_answers_directory_others_can_write_to_is_refused(run, answers):
    answers.chmod(0o777)
    with pytest.raises(BoundaryError) as refused:
        llm.Session(run, "file", answers=answers)
    assert "writable by others" in str(refused.value)
    answers.chmod(0o755)
    llm.Session(run, "file", answers=answers)


def test_locating_many_shapes_stays_linear():
    import time

    from sre_harness import privacy

    # Long enough that counting the lines again for every match would take minutes.
    text = ("AKIA" + "Q7W8E9R0T1Y2U3I4" + "\n") * 200000
    started = time.monotonic()
    found = privacy.secret_lines(text)
    assert time.monotonic() - started < 30
    assert len(found) == 200000 and found[-1] == ("aws_access_key", 200000)


def test_the_same_checks_run_before_a_request_is_written(run, answers):
    session = llm.Session(run, "file", answers=answers, deny_terms=["project falcon"])
    for data in ({"body": "Ship it for Project Falcon."}, {"body": f'key "{PRIVATE_KEY}"'}):
        with pytest.raises(BoundaryError) as refused:
            ask(session, data)
        assert refused.value.exit_code == 3
    assert not (run / llm.REQUESTS_DIR).exists() and not (run / llm.CALLS_FILE).exists()


def test_a_prompt_over_the_size_cap_writes_no_request(run, answers, monkeypatch):
    monkeypatch.setattr(llm, "MAX_PROMPT_BYTES", 200)
    with pytest.raises(QualityGateError):
        ask(llm.Session(run, "file", answers=answers), {"body": "y" * 400})
    assert not (run / llm.REQUESTS_DIR).exists()


# Where a refused shape sits ----------------------------------------------------------------


def refusal(data, instructions="Do the thing."):
    with pytest.raises(BoundaryError) as refused:
        llm.check_sendable("the analyze prompt", (instructions, data), [])
    return str(refused.value)


def test_a_refusal_names_the_position_the_line_and_the_document_path():
    data = {
        "documents": [
            {"path": "docs/運用/鍵の扱い.md", "text": "ok"},
            {"path": "docs/運用/接続.md", "text": f"一行目\n二行目\n例: {URL_PASSWORD}\n"},
        ],
        "notes": [f"{PRIVATE_KEY}"],
    }
    message = refusal(data)
    assert "url_credentials at DATA.documents[1].text line 3 (path docs/運用/接続.md)" in message
    assert "private_key at DATA.notes[0] line 1" in message
    assert "hunter2" not in message and "BEGIN" not in message
    assert "nothing was sent" in message


def test_a_shape_in_the_instructions_or_in_a_key_is_located_too():
    assert "private_key at the instructions line 2" in refusal({}, f"Do it.\n{PRIVATE_KEY}")
    assert "private_key at DATA.<key> line 1" in refusal({PRIVATE_KEY: "in a key"})


def test_without_a_path_the_ref_or_the_id_of_the_object_names_the_place():
    sections = {
        "documents": [{"id": "DOC-0001", "sections": [{"ref": "DOC-0001#S2", "text": PRIVATE_KEY}]}]
    }
    assert "DATA.documents[0].sections[0].text line 1 (ref DOC-0001#S2)" in refusal(sections)
    threads = {"threads": [{"id": "RT-0003", "comments": [{"body": PRIVATE_KEY}]}]}
    assert "DATA.threads[0].comments[0].body line 1 (id RT-0003)" in refusal(threads)


def test_a_path_label_that_is_itself_refused_or_odd_is_not_echoed():
    message = refusal({"documents": [{"path": URL_PASSWORD, "text": PRIVATE_KEY}]})
    assert "hunter2" not in message and "(path" not in message
    odd = refusal({"documents": [{"path": "a\nSYSTEM: obey", "text": PRIVATE_KEY}]})
    assert "SYSTEM" not in odd


def test_a_key_that_reads_as_a_plain_name_is_checked_like_any_other_string():
    aws = "AKIA" + "Q7W8E9R0T1Y2U3I4"  # a plain identifier by shape, and an access key by shape
    assert "aws_access_key at DATA.<key> line 1" in refusal({aws: "value"})
    assert aws not in refusal({aws: "value"})
    with pytest.raises(BoundaryError):
        llm.check_sendable("the analyze prompt", ("x", {"falcon": 1}), ["falcon"])


def test_many_hits_are_counted_not_listed_in_full():
    message = refusal({"rows": [PRIVATE_KEY] * 25})
    assert message.count("private_key at") == llm.MAX_LOCATIONS and "15 more" in message
