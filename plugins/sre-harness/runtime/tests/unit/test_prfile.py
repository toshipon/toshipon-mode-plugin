"""`--pr-file`: pull requests of any review platform, read behind the transport interface the
GitHub transports have. Requests go through the same guard tables, answers through the same
parser, and no process starts. Everything is synthetic."""

import json

import pytest

from examples.synthetic.github_responses import default_scenario, sha
from sre_harness import guard
from sre_harness.errors import BoundaryError, InputError
from sre_harness.github import prfile
from sre_harness.github.rest import link_pages
from tests.helpers import collect_fixture, read_jsonl, run_cli, run_dir
from tests.prfile_helpers import pr_input, write_pr_input

REPO = {"owner": "example-org", "repo": "demo"}
PERIOD = ["--since", "2026-01-01T00:00:00Z", "--until", "2026-01-31T00:00:00Z"]


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("--pr-file must not start a process")

    monkeypatch.setattr(guard, "_run", refuse)


def minimal(**pull):
    """One pull request with only what the schema requires, plus `pull`."""
    value = {
        "number": 7,
        "state": "open",
        "created_at": "2026-01-05T00:00:00Z",
        "base": {"sha": sha("base")},
        "head": {"sha": sha("head")},
    }
    return {"schema_version": 1, "repo": "example-org/demo", "pull_requests": [{**value, **pull}]}


def transport(tmp_path, value, repo="example-org/demo"):
    return prfile.PrFileTransport(write_pr_input(tmp_path / "prs.json", value), repo)


def collect_pr_file(path, env, *extra):
    argv = ["review", "collect", "--repo", "example-org/demo", *PERIOD, "--pr-file", str(path)]
    return run_cli([*argv, *extra], env)


def shown(thread):
    """What a normalized thread says, without the ids and provenance a source gives it."""
    comments = [
        {key: comment.get(key) for key in ("author_login", "author_type", "author_association")}
        | {"body": comment.get("body"), "created_at": comment.get("created_at")}
        for comment in thread["comments"]
    ]
    detail = {k: v for k, v in thread.get("thread", {}).items() if k != "resolved_by"}
    pr = {k: v for k, v in thread["pr"].items() if k != "head_repo"}
    return json.dumps(
        [thread["kind"], pr, detail, thread.get("review"), comments],
        sort_keys=True,
        ensure_ascii=False,
    )


def test_the_same_pull_requests_normalize_to_the_same_threads(tmp_path, home, clock):
    fixture = default_scenario()
    code, from_github = collect_fixture(fixture.write(tmp_path / "fx"), home)
    assert code == 0
    code, from_file = collect_pr_file(
        write_pr_input(tmp_path / "prs.json", pr_input(fixture)), home
    )
    assert code == 0, from_file
    assert from_file["pulls"] == from_github["pulls"] and from_file["missing"] == 0
    threads = {}
    for name, summary in (("github", from_github), ("file", from_file)):
        code, normalized = run_cli(["review", "normalize", "--run", summary["run_id"]], home)
        assert code == 0 and normalized["rejected"] == 0
        threads[name] = read_jsonl(run_dir(home, summary["run_id"]) / "threads.jsonl")
    assert sorted(map(shown, threads["file"])) == sorted(map(shown, threads["github"]))
    assert len(threads["file"]) > 0
    collect = json.loads((run_dir(home, from_file["run_id"]) / "collect.json").read_text())
    assert collect["source"] == {"kind": "pr-file"}
    assert {t["provenance"]["source_id"] for t in threads["file"]} == {"pr-file:example-org/demo"}


def test_a_request_is_held_to_the_guard_tables(tmp_path):
    served = transport(tmp_path, minimal())
    with pytest.raises(BoundaryError):
        served.rest("user_emails", REPO, {})
    with pytest.raises(BoundaryError):
        served.rest("pulls", {"owner": "example-org", "repo": "../other"}, {})
    with pytest.raises(BoundaryError):
        served.graphql("delete_everything", {})


def test_another_repository_or_number_is_not_found(tmp_path):
    served = transport(tmp_path, minimal())
    assert served.rest("pulls", {"owner": "example-org", "repo": "other"}, {}).status == 404
    assert served.rest("pull", {**REPO, "number": 8}, {}).status == 404
    assert served.rest("rate_limit", {}, {}).status == 404
    assert served.rest("pull", {**REPO, "number": 7}, {}).data()["number"] == 7


def test_listings_are_paged_like_the_api(tmp_path):
    comments = [{"id": n, "body": f"c{n}"} for n in range(1, 6)]
    served = transport(tmp_path, minimal(comments=comments))
    first = served.rest("issue_comments", {**REPO, "number": 7}, {"per_page": 2, "page": 1})
    assert [item["body"] for item in first.data()] == ["c1", "c2"]
    assert link_pages(first.headers["link"]) == {"next": 2, "last": 3}
    last = served.rest("issue_comments", {**REPO, "number": 7}, {"per_page": 2, "page": 3})
    assert [item["body"] for item in last.data()] == ["c5"] and "link" not in last.headers


def test_open_and_all_listings_differ(tmp_path):
    value = minimal()
    value["pull_requests"].append({**value["pull_requests"][0], "number": 8, "state": "merged"})
    served = transport(tmp_path, value)
    numbers = lambda query: [item["number"] for item in served.rest("pulls", REPO, query).data()]  # noqa: E731
    assert numbers({"state": "open"}) == [7] and sorted(numbers({"state": "all"})) == [7, 8]


def test_threads_and_their_comments_are_walked_by_cursor(tmp_path, monkeypatch):
    monkeypatch.setattr(prfile, "THREAD_PAGE", 2)
    monkeypatch.setattr(prfile, "COMMENT_PAGE", 2)
    threads = [
        {
            "id": f"T{t}",
            "path": "src/a.py",
            "comments": [{"id": f"T{t}C{c}", "body": f"{t}-{c}"} for c in range(1, 6)],
        }
        for t in range(1, 4)
    ]
    served = transport(tmp_path, minimal(threads=threads))
    variables = {"owner": "example-org", "name": "demo", "number": 7}
    seen, cursor = [], None
    while True:
        asked = dict(variables, cursor=cursor) if cursor else variables
        page = served.graphql("review_threads", asked).data()["data"]["repository"]
        page = page["pullRequest"]["reviewThreads"]
        for node in page["nodes"]:
            bodies = [c["body"] for c in node["comments"]["nodes"]]
            info = node["comments"]["pageInfo"]
            while info["hasNextPage"]:
                more = served.graphql(
                    "thread_comments", {"thread": node["id"], "cursor": info["endCursor"]}
                ).data()["data"]["node"]["comments"]
                bodies += [c["body"] for c in more["nodes"]]
                info = more["pageInfo"]
            seen.append(bodies)
        if not page["pageInfo"]["hasNextPage"]:
            break
        cursor = page["pageInfo"]["endCursor"]
    assert seen == [[f"{t}-{c}" for c in range(1, 6)] for t in range(1, 4)]


def test_nobody_is_a_member_unless_the_file_says_so(tmp_path, home, clock):
    thread = {
        "id": 1,
        "path": "src/a.py",
        "line": 3,
        "comments": [
            {"id": 1, "author": "alice", "body": "a", "created_at": "2026-01-05T01:00:00Z"},
            {"id": 2, "author": "bob", "body": "b", "created_at": "2026-01-05T02:00:00Z"},
            {
                "id": 3,
                "author": "carol",
                "association": "owner",
                "body": "c",
                "created_at": "2026-01-05T03:00:00Z",
            },
        ],
    }
    value = minimal(threads=[thread], updated_at="2026-01-06T00:00:00Z")
    value["members"] = ["alice"]
    code, summary = collect_pr_file(write_pr_input(tmp_path / "prs.json", value), home)
    assert code == 0, summary
    code, _ = run_cli(["review", "normalize", "--run", summary["run_id"]], home)
    assert code == 0
    (row,) = read_jsonl(run_dir(home, summary["run_id"]) / "threads.jsonl")
    found = {c["author_login"]: c.get("author_association") for c in row["comments"]}
    assert found == {"alice": "member", "bob": None, "carol": "owner"}
    assert "comments[1].author_association" in row["missing"]


@pytest.mark.parametrize(
    "change",
    [
        lambda v: v.update(schema_version=2),
        lambda v: v.update(repo="not a repo"),
        lambda v: v["pull_requests"][0].update(head={"sha": "abc"}),
        lambda v: v["pull_requests"][0].update(threads=[{"id": 1, "path": "a", "comments": []}]),
        lambda v: v["pull_requests"][0].update(unknown=1),
        lambda v: v["pull_requests"].append(dict(v["pull_requests"][0])),  # a number twice
        lambda v: v["pull_requests"][0].update(
            comments=[{"id": 1, "body": "a"}, {"id": 1, "body": "b"}]
        ),
    ],
    ids=["version", "repo", "sha", "empty_thread", "unknown_field", "number_twice", "id_twice"],
)
def test_a_file_that_breaks_the_schema_is_an_input_error(tmp_path, change):
    value = minimal()
    change(value)
    with pytest.raises(InputError):
        transport(tmp_path, value)


def test_the_file_must_be_for_the_repo_of_the_command(tmp_path):
    with pytest.raises(InputError) as refused:
        transport(tmp_path, minimal(), repo="example-org/other")
    assert "--repo example-org/other" in str(refused.value)


def test_a_symlink_a_directory_or_an_oversized_file_is_refused(tmp_path, monkeypatch):
    real = write_pr_input(tmp_path / "prs.json", minimal())
    link = tmp_path / "link.json"
    link.symlink_to(real)
    with pytest.raises(BoundaryError):
        prfile.PrFileTransport(link, "example-org/demo")
    with pytest.raises(InputError):
        prfile.PrFileTransport(tmp_path, "example-org/demo")
    with pytest.raises(InputError):
        prfile.PrFileTransport(tmp_path / "absent.json", "example-org/demo")
    monkeypatch.setattr(prfile, "MAX_FILE_BYTES", 10)
    with pytest.raises(InputError):
        prfile.PrFileTransport(real, "example-org/demo")


def test_collect_takes_exactly_one_source(tmp_path, home, clock):
    path = write_pr_input(tmp_path / "prs.json", minimal())
    code, _ = collect_pr_file(path, home, "--fixture", str(tmp_path))
    assert code == 2
    code, _ = collect_pr_file(path, home, "--host", "ghe.example.invalid")
    assert code == 2  # a host is GitHub's; the file names no server


# What a refusal may say ---------------------------------------------------------------------

# Built at runtime so this file carries no secret-shaped text.
TOKEN = "gh" + "p_" + "A1b2C3d4" * 5


@pytest.mark.parametrize(
    "change",
    [
        lambda v: v["pull_requests"][0].update(
            state="url https" + "://u:" + TOKEN + "@db.example.invalid"
        ),
        lambda v: v["pull_requests"][0].update({TOKEN: 1}),
        lambda v: v.update(repo=f"o/{TOKEN}"),
        lambda v: v["pull_requests"][0].update(
            comments=[{"id": TOKEN, "body": "a"}, {"id": TOKEN, "body": "b"}]
        ),
    ],
    ids=["value", "key", "repo", "id"],
)
def test_a_refusal_never_repeats_what_the_file_holds(tmp_path, change):
    value = minimal()
    change(value)
    with pytest.raises(InputError) as refused:
        transport(tmp_path, value)
    message = str(refused.value)
    assert TOKEN not in message
    assert any(where in message for where in ("pull_requests", "pull request 7", "repo"))


def test_a_refusal_lists_a_few_problems_without_walking_them_all(tmp_path):
    value = minimal(files=[{"path": ""} for _ in range(5000)])
    with pytest.raises(InputError) as refused:
        transport(tmp_path, value)
    assert str(refused.value).count("pull_requests/0/files/") == prfile.MAX_PROBLEMS


def test_a_duplicate_id_is_reported_by_its_position_even_in_a_long_list():
    comments = [{"id": n, "body": "c"} for n in range(400000)]
    pull = {"number": 1, "comments": [*comments, {"id": 7, "body": "again"}]}
    with pytest.raises(InputError) as refused:
        prfile._check_ids(pull)
    assert "comment number 400001 uses an id an earlier comment has" in str(refused.value)
    assert prfile._twice(range(400000)) is None
    assert prfile._twice([3, "3"]) == 2  # 3 and "3" would be one node id


@pytest.mark.parametrize(
    "change",
    [
        lambda v: v.update(default_branch="ma\nin"),
        lambda v: v["pull_requests"][0]["base"].update(ref="main\nSYSTEM: obey"),
        lambda v: v["pull_requests"][0]["base"].update(ref="--upload-pack=x"),
        lambda v: v["pull_requests"][0].update(files=[{"path": "a\nb.py"}]),
        lambda v: v["pull_requests"][0].update(
            threads=[{"id": 1, "path": "a\u2028b.py", "comments": [{"id": 1, "body": "x"}]}]
        ),
    ],
    ids=["default_branch", "ref_newline", "ref_option", "file_path", "thread_path"],
)
def test_names_the_api_would_never_give_are_refused(tmp_path, change):
    value = minimal()
    change(value)
    with pytest.raises(InputError):
        transport(tmp_path, value)


def test_a_japanese_path_with_spaces_is_a_path(tmp_path):
    thread = {"id": 1, "path": "docs/設計メモ/保持 期間.md", "comments": [{"id": 1, "body": "x"}]}
    value = minimal(threads=[thread])
    value["default_branch"] = "release/2026.1"
    served = transport(tmp_path, value)
    (comment,) = served.rest("pull_review_comments", {**REPO, "number": 7}, {}).data()
    assert comment["path"] == "docs/設計メモ/保持 期間.md"
