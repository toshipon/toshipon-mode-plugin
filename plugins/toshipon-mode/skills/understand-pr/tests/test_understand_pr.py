import contextlib
import io
import json
import os
import stat
import textwrap
import unittest
from pathlib import Path

from support import RepoCase, git

from understand_pr import check, cli, collect
from understand_pr.model import validate
from understand_pr.render import RenderError, render


def run_cli(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli.main(list(args))
    return code, json.loads(out.getvalue())


def embedded(page):
    start = page.index('<script type="application/json" id="pr-data">') + len(
        '<script type="application/json" id="pr-data">'
    )
    return page[start : page.index("</script>", start)]


class Validation(RepoCase):
    def errors(self, analysis):
        return validate(analysis, self.bundle, self.read_file)

    def test_an_analysis_grounded_in_the_pinned_revisions_passes(self):
        self.assertEqual(self.errors(self.analysis), [])

    def test_a_changed_file_left_out_is_an_error(self):
        analysis = self.changed(lambda a: a["files"].pop(1))
        self.assertIn(
            "files: app/old.py is changed by the PR but not listed", self.errors(analysis)
        )

    def test_a_file_without_a_reference_needs_a_reason(self):
        analysis = self.changed(lambda a: a["files"][1].pop("uncovered_reason"))
        self.assertTrue(any("uncovered_reason" in e for e in self.errors(analysis)))

    def test_a_quote_that_is_not_at_that_revision_is_refused(self):
        def mutate(a):
            a["claims"][0]["evidence"][0]["side"] = "base"

        self.assertTrue(
            any(
                "quote is not in app/config.py#L1-L1 at base" in e
                for e in self.errors(self.changed(mutate))
            )
        )

    def test_a_line_range_outside_the_file_is_refused(self):
        def mutate(a):
            a["claims"][0]["evidence"][0]["lines"] = [1, 99]

        self.assertTrue(any("lines must be" in e for e in self.errors(self.changed(mutate))))

    def test_a_fact_needs_evidence_and_an_unknown_says_where_it_looked(self):
        def mutate(a):
            a["claims"][0]["evidence"] = []
            a["claims"][3].pop("searched")

        errors = self.errors(self.changed(mutate))
        self.assertTrue(any("a fact needs at least one evidence" in e for e in errors))
        self.assertTrue(any("'searched'" in e for e in errors))

    def test_a_reference_to_an_unknown_id_is_an_error(self):
        analysis = self.changed(lambda a: a["risks"][0]["claims"].append("c99"))
        self.assertTrue(any("unknown id 'c99'" in e for e in self.errors(analysis)))

    def test_an_analysis_of_another_head_is_refused(self):
        analysis = self.changed(lambda a: a["pr"].update(head=self.shas["base"]))
        self.assertTrue(any(e.startswith("pr.head") for e in self.errors(analysis)))

    def test_a_choice_question_has_exactly_one_correct_answer(self):
        analysis = self.changed(lambda a: a["quiz"][0]["choices"][1].update(correct=True))
        self.assertTrue(any("exactly one choice" in e for e in self.errors(analysis)))

    def test_an_independent_test_says_what_was_run_and_when(self):
        analysis = self.changed(lambda a: a["tests"][1].pop("command"))
        self.assertTrue(any("'command'" in e for e in self.errors(analysis)))

    def test_the_overview_says_what_it_is_about_what_was_wrong_and_what_changes(self):
        for key in ("headline", "about", "problem", "change"):
            with self.subTest(key):
                analysis = self.changed(lambda a, key=key: a["summary"].pop(key))
                self.assertIn(f"summary: '{key}' must be non-empty text", self.errors(analysis))

    def test_the_overview_does_not_lean_on_names_only_the_repository_knows(self):
        for name in ("ADR 0189", "§5.2", "--deny-terms", "content_hash", "app/config.py", "d1"):
            with self.subTest(name):
                bare = self.changed(lambda a, n=name: a["summary"].update(problem=f"{n} が古い。"))
                self.assertTrue(
                    any(e.startswith(f"summary.problem: {name!r}") for e in self.errors(bare))
                )
                for gloss in (f"設定の記録（{name}）が古い。", f"The record ({name}) is old."):
                    glossed = self.changed(lambda a, g=gloss: a["summary"].update(problem=g))
                    self.assertEqual(self.errors(glossed), [])

    def test_plain_words_that_look_technical_pass_in_the_overview(self):
        text = "Node.js と S3 を使う CI/CD で、SHA-256 の計算と 24/7 の監視が HTTP 500 で止まる。"
        analysis = self.changed(lambda a: a["summary"].update(problem=text))
        self.assertEqual(self.errors(analysis), [])

    def test_a_reason_or_an_alternative_without_a_basis_is_refused(self):
        def drop(a):
            a["decisions"][0]["why"].pop("basis")
            a["decisions"][0]["alternatives"][0].pop("basis")

        errors = self.errors(self.changed(drop))
        for where in ("decisions[0] d1 why", "decisions[0] d1 alternatives[0]"):
            self.assertTrue(any(e.startswith(f"{where}: basis must be") for e in errors), errors)
        bare = self.changed(lambda a: a["decisions"][0].update(why="Peak is 45 s."))
        self.assertTrue(any("'why' must be an object" in e for e in self.errors(bare)))

    def test_an_invented_reason_cannot_pass_as_the_authors(self):
        made_up = "The supplier asked for 60 seconds in the contract."

        def without_source(a):
            a["decisions"][0]["why"] = {"basis": "author", "text": made_up}
            a["decisions"][0].pop("claims")

        def with_a_made_up_quote(a):
            a["decisions"][0]["why"]["text"] = made_up
            a["decisions"][0]["why"]["evidence"][0]["quote"] = made_up

        self.assertEqual(
            self.errors(self.changed(without_source)),
            ["decisions[0] d1 why: the author's record must be quoted in 'evidence'"],
        )
        errors = self.errors(self.changed(with_a_made_up_quote))
        self.assertTrue(
            any("decisions[0] d1 why evidence[0]: quote is not in" in e for e in errors)
        )

    def test_an_invented_alternative_cannot_pass_as_the_authors(self):
        analysis = self.changed(
            lambda a: a["decisions"][0]["alternatives"][1].update(basis="author")
        )
        self.assertEqual(
            self.errors(analysis),
            ["decisions[0] d1 alternatives[1]: the author's record must be quoted in 'evidence'"],
        )

    def test_what_is_not_recorded_may_stay_empty_but_says_where_it_looked(self):
        analysis = self.changed(lambda a: a["decisions"][0]["alternatives"][0].pop("tradeoff"))
        self.assertEqual(self.errors(analysis), [])
        for key in ("why", "alternatives"):
            with self.subTest(key):

                def forget(a, key=key):
                    item = a["decisions"][1][key]
                    (item if key == "why" else item[0]).pop("searched")

                self.assertTrue(
                    any("'searched' must be" in e for e in self.errors(self.changed(forget)))
                )

    def test_infrastructure_changes_name_every_area(self):
        def mutate(a):
            a["iac"] = {"applies": True, "areas": [{"area": "iam", "finding": "none"}]}

        errors = self.errors(self.changed(mutate))
        for area in ("network", "data-protection", "availability", "destructive"):
            self.assertIn(f"iac: area '{area}' is missing", errors)


class Rendering(RepoCase):
    def test_text_of_the_pr_cannot_close_the_data_or_run_script(self):
        hostile = "</script><img src=x onerror=alert(1)><!--"
        self.bundle["title"] = hostile
        analysis = self.changed(lambda a: a["summary"].update(problem=hostile))
        page, _ = render(analysis, self.bundle)
        self.assertNotIn(hostile, page)
        self.assertNotIn("<img src=x", page)
        data = json.loads(embedded(page))
        self.assertEqual(data["summary"]["problem"], hostile)
        self.assertEqual(check.static_check(page)["errors"], [])

    def test_secrets_are_masked_before_they_reach_the_page(self):
        token = "AKIA" + "ABCDEFGHIJKLMNOP"
        analysis = self.changed(lambda a: a["claims"][0].update(text=f"key {token}"))
        page, notes = render(analysis, self.bundle)
        self.assertNotIn(token, page)
        self.assertIn("aws_access_key", notes["redacted_shapes"])

    def test_a_term_that_must_not_be_shared_stops_the_page(self):
        with self.assertRaises(RenderError):
            render(self.analysis, self.bundle, deny_terms=["tidepool"])

    def test_every_link_to_a_file_is_pinned_to_a_commit(self):
        page, _ = render(self.analysis, self.bundle)
        data = json.loads(embedded(page))
        urls = [e["url"] for c in data["claims"] for e in c["evidence"] if e["source"] == "file"]
        urls += [f["url"] for f in data["files"]]
        urls += [e["url"] for e in data["decisions"][0]["why"]["evidence"]]
        self.assertTrue(urls)
        for url in urls:
            self.assertRegex(url, r"/blob/[0-9a-f]{40}/")
        deleted = next(f for f in data["files"] if f["path"] == "app/old.py")
        self.assertIn(self.shas["base"], deleted["url"])

    def test_a_quote_of_the_author_links_to_the_commit_or_names_who_commented(self):
        comment = {"source": "comment", "id": 11, "quote": "enough at month end"}
        analysis = self.changed(
            lambda a: a["decisions"][0]["alternatives"][0]["evidence"].append(comment)
        )
        page, _ = render(analysis, self.bundle)
        commit, comment = json.loads(embedded(page))["decisions"][0]["alternatives"][0]["evidence"]
        self.assertEqual(
            commit["url"], f"https://github.com/example/tidepool/commit/{self.shas['head']}"
        )
        self.assertEqual((comment["url"][-4:], comment["by"]), ("#c11", "reviewer"))

    def test_render_refuses_an_analysis_that_does_not_validate(self):
        work = self.write_work(self.changed(lambda a: a["files"].pop()))
        code, out = run_cli("render", "--work", str(work), "--root", str(self.repo))
        self.assertEqual(code, 1)
        self.assertFalse(out["ok"])
        self.assertFalse((self.repo / ".understand-pr" / "pr-7-abc.html").exists())

    def test_render_writes_the_page_next_to_its_work_directory(self):
        work = self.write_work()
        code, out = run_cli(
            "render", "--work", str(work), "--root", str(self.repo), "--mode", "reviewer"
        )
        self.assertEqual(code, 0, out)
        page = Path(out["html"]).read_text(encoding="utf-8")
        self.assertEqual(Path(out["html"]).name, f"pr-7-{self.shas['head'][:7]}.html")
        self.assertEqual(json.loads(embedded(page))["mode"], "reviewer")
        self.assertEqual(out["uncovered"], ["app/old.py"])


class StaticCheck(unittest.TestCase):
    PAGE = (
        '<html><head><meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'\"><style>a{{}}</style></head><body>{extra}"
        '<script type="application/json" id="pr-data">{{}}</script></body></html>'
    )

    def test_a_page_that_loads_nothing_passes(self):
        self.assertTrue(check.static_check(self.PAGE.format(extra=""))["ok"])

    def test_a_page_that_loads_a_resource_fails(self):
        for extra in (
            '<script src="https://cdn.example/x.js"></script>',
            '<link rel="stylesheet" href="https://cdn.example/x.css">',
            '<img src="https://example.com/p.png">',
            '<div style="background:url(https://example.com/p.png)"></div>',
        ):
            self.assertFalse(check.static_check(self.PAGE.format(extra=extra))["ok"], extra)

    def test_a_page_without_a_restrictive_policy_fails(self):
        page = self.PAGE.format(extra="").replace("default-src 'none'", "default-src *")
        self.assertFalse(check.static_check(page)["ok"])


class Locate(unittest.TestCase):
    def test_a_quote_across_wrapped_lines_is_found(self):
        text = "one\nthe upstream answers\n  within 45 seconds\nend\n"
        self.assertEqual(cli.locate_quote(text, "answers within 45"), [[2, 3]])
        self.assertEqual(cli.locate_quote(text, "absent words"), [])


FAKE_GH = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, os, sys
    args = sys.argv[1:]
    if args[:2] == ["pr", "view"]:
        print(open(os.environ["FAKE_PR"]).read())
    elif args[0] == "api" and os.environ.get("FAKE_API_FAILS"):
        sys.stderr.write("HTTP 403\\n"); sys.exit(1)
    elif args[0] == "api":
        print(json.dumps([[{"id": 5, "user": {"login": "r"}, "body": "see ADR 1",
                            "html_url": "https://github.com/example/tidepool/pull/7#c5"}]]))
    else:
        sys.exit(2)
    """)


class Collect(RepoCase):
    def setUp(self):
        super().setUp()
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text(FAKE_GH, encoding="utf-8")
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        pr = {
            "number": 7,
            "title": "Raise",
            "url": "https://github.com/example/tidepool/pull/7",
            "body": "Raise the timeout",
            "state": "OPEN",
            "author": {"login": "someone"},
            "baseRefName": "main",
            "headRefName": "longer",
            "baseRefOid": self.shas["base"],
            "headRefOid": self.shas["head"],
            "files": [
                {"path": "app/config.py", "additions": 1, "deletions": 1},
                {"path": "app/old.py", "additions": 0, "deletions": 1},
                {"path": "docs/adr/0001-longer-timeout.md", "additions": 5, "deletions": 0},
            ],
            "commits": [{"oid": "a" * 40, "messageHeadline": "Raise", "messageBody": "Peak."}],
            "reviews": [],
            "statusCheckRollup": [],
        }
        (self.tmp / "pr.json").write_text(json.dumps(pr), encoding="utf-8")
        self.env = {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "FAKE_PR": str(self.tmp / "pr.json"),
        }
        self.saved = {k: os.environ.get(k) for k in (*self.env, "FAKE_API_FAILS")}
        os.environ.update(self.env)
        self.addCleanup(self.restore)

    def restore(self):
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_collect_writes_a_bundle_and_keeps_the_output_out_of_commits(self):
        code, out = run_cli("collect", "7", "--root", str(self.repo))
        self.assertEqual(code, 0, out)
        bundle = json.loads((Path(out["work"]) / "bundle.json").read_text(encoding="utf-8"))
        self.assertEqual(
            {f["path"]: f["status"] for f in bundle["files"]},
            {"app/config.py": "M", "app/old.py": "D", "docs/adr/0001-longer-timeout.md": "A"},
        )
        self.assertEqual(bundle["comments"][0]["id"], 5)
        self.assertEqual(
            bundle["commits"], [{"oid": "a" * 40, "headline": "Raise", "body": "Peak."}]
        )
        self.assertIn("docs/adr/0001-longer-timeout.md", bundle["linked_docs"])
        self.assertIn(
            {"what": "CI checks", "why": "the PR reports no checks"}, bundle["unavailable"]
        )
        self.assertIn("TIMEOUT = 60", (Path(out["work"]) / "pr.diff").read_text())
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        run_cli("collect", "7", "--root", str(self.repo))
        exclude = (self.repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
        self.assertEqual(exclude.count("/.understand-pr/"), 1)

    def test_what_cannot_be_fetched_is_recorded_not_dropped(self):
        os.environ["FAKE_API_FAILS"] = "1"
        code, out = run_cli("collect", "7", "--root", str(self.repo))
        self.assertEqual(code, 0, out)
        whats = [u["what"] for u in out["unavailable"]]
        self.assertIn("review comments", whats)
        self.assertIn("conversation comments", whats)

    def test_an_output_directory_that_git_already_ignores_is_left_alone(self):
        (self.repo / ".gitignore").write_text(".understand-pr/\n", encoding="utf-8")
        self.assertEqual(collect.ensure_ignored(self.repo), "already ignored")


@unittest.skipUnless(check.find_chrome(), "no Chrome to run the page's self test")
class Browser(RepoCase):
    def test_the_page_passes_its_self_test_at_desktop_and_phone_width_in_both_schemes(self):
        work = self.write_work()
        code, out = run_cli("render", "--work", str(work), "--root", str(self.repo))
        self.assertEqual(code, 0, out)
        results = check.browser_check(Path(out["html"]), check.find_chrome())
        for name, result in results.items():
            self.assertTrue(result["ok"], (name, result))
        self.assertEqual(results["phone"]["info"]["width"], 390)
        self.assertTrue(results["phone-dark"]["info"]["dark"])


if __name__ == "__main__":
    unittest.main()


class EveryRuleRefuses(RepoCase):
    """Each broken analysis is refused with a message that names the rule."""

    CASES = {
        "must be 'understand-pr/analysis@3'": lambda a: a.update(schema="x"),
        "is not example/tidepool#7": lambda a: a["pr"].update(number=8),
        "status must be one of": lambda a: a["claims"][0].update(status="maybe"),
        "evidence must be a list": lambda a: a["claims"][0].update(evidence="x"),
        "must be an object": lambda a: a["claims"][0]["evidence"].append("x"),
        "quote must be at least": lambda a: a["claims"][0]["evidence"][0].update(quote="T"),
        "not in the PR description": lambda a: a["claims"][2]["evidence"][1].update(
            quote="no such words here"
        ),
        "is not a comment of this PR": lambda a: a["claims"][2]["evidence"][0].update(id=99),
        "quote is not in comment 11": lambda a: a["claims"][2]["evidence"][0].update(
            quote="something else"
        ),
        "is not among the PR's checks": lambda a: a["claims"][2]["evidence"][2].update(name="lint"),
        "unknown evidence source": lambda a: a["claims"][0]["evidence"][0].update(source="wiki"),
        "side must be one of": lambda a: a["claims"][0]["evidence"][0].update(side="tip"),
        "path is missing": lambda a: a["claims"][0]["evidence"][0].update(path=""),
        "does not exist at head": lambda a: a["claims"][0]["evidence"][0].update(path="app/old.py"),
        "duplicate node id": lambda a: a["diagram"]["nodes"].append(dict(a["diagram"]["nodes"][0])),
        "kind must be one of": lambda a: a["diagram"]["nodes"][0].update(kind="cloud"),
        "layer must be": lambda a: a["diagram"]["nodes"][0].update(layer=-1),
        "refers to unknown node": lambda a: a["diagram"]["edges"][0].update(to="nowhere"),
        "diagram: must be an object": lambda a: a.update(diagram=[]),
        "'review_decisions' must name": lambda a: a["summary"].update(review_decisions=[]),
        "list the main risks": lambda a: a.update(risks=[]),
        "severity must be one of": lambda a: a["risks"][0].update(severity="huge"),
        "name at least one alternative": lambda a: a["decisions"][0].update(alternatives=[]),
        "say that none is recorded": lambda a: a["decisions"][0].update(alternatives="none"),
        "alternatives[0]: must be an object": lambda a: a["decisions"][0].update(
            alternatives=["Retry"]
        ),
        "alternatives[1]: 'tradeoff' must be non-empty": lambda a: a["decisions"][0][
            "alternatives"
        ][1].pop("tradeoff"),
        "'unrecorded' stands alone": lambda a: a["decisions"][1]["alternatives"].append(
            {"basis": "inference", "option": "Keep it", "tradeoff": "Dead code stays"}
        ),
        "'text' must be left out": lambda a: a["decisions"][1]["why"].update(text="It was dead."),
        "only the author's record carries evidence": lambda a: a["decisions"][0]["why"].update(
            basis="inference"
        ),
        "why: evidence must be a list": lambda a: a["decisions"][0]["why"].update(evidence="x"),
        "why evidence[0]: must be an object": lambda a: a["decisions"][0]["why"].update(
            evidence=["x"]
        ),
        "holds no words of the author": lambda a: a["decisions"][0]["why"].update(
            evidence=[{"source": "check", "name": "test"}]
        ),
        "is not a commit of this PR": lambda a: a["decisions"][0]["alternatives"][0]["evidence"][
            0
        ].update(oid="0" * 40),
        "quote is not in the message of commit": lambda a: a["decisions"][0]["alternatives"][0][
            "evidence"
        ][0].update(quote="something else"),
        "'affected' refers to unknown id": lambda a: a["scenarios"][0]["affected"].append("x"),
        "kind must be one of ('claimed'": lambda a: a["tests"][0].update(kind="vibes"),
        "a claimed result must cite": lambda a: a["tests"][0].update(claims=[]),
        "must say how the change is rolled out": lambda a: a.pop("migration"),
        "iac: must be an object": lambda a: a.pop("iac"),
        "'reason' must be non-empty": lambda a: a["iac"].update(reason=""),
        "id must be text starting with 'k'": lambda a: a["checklist"][0].update(id="x1"),
        "duplicate id r1": lambda a: a["risks"].append(dict(a["risks"][0])),
        "a choice question needs at least two": lambda a: a["quiz"][0].update(choices=[]),
        "an explain question needs a rubric": lambda a: a["quiz"][1].update(rubric=[]),
        "a question must rest on": lambda a: a["quiz"][0].update(claims=[]),
        "is not a file this PR changes": lambda a: a["files"].append(
            {"path": "README.md", "role": "x", "covered_by": ["c1"]}
        ),
        "is listed 2 times": lambda a: a["files"].append(dict(a["files"][0])),
        "'what' must be non-empty": lambda a: a.update(unavailable=[{"why": "x"}]),
        "'claims' must be a list": lambda a: a["risks"][0].update(claims="c1"),
    }

    def test_each_rule(self):
        for message, mutate in self.CASES.items():
            with self.subTest(message):
                errors = validate(self.changed(mutate), self.bundle, self.read_file)
                self.assertTrue(any(message in e for e in errors), errors)


class Commands(RepoCase):
    def test_validate_and_locate_report_as_json(self):
        work = self.write_work()
        code, out = run_cli("validate", "--work", str(work), "--root", str(self.repo))
        self.assertEqual((code, out["errors"]), (0, []))
        code, out = run_cli(
            "locate",
            "--work",
            str(work),
            "--root",
            str(self.repo),
            "--path",
            "app/config.py",
            "--quote",
            "TIMEOUT = 30",
            "--side",
            "base",
        )
        self.assertEqual((code, out["lines"]), (0, [[1, 1]]))
        code, out = run_cli(
            "locate",
            "--work",
            str(work),
            "--root",
            str(self.repo),
            "--path",
            "app/old.py",
            "--quote",
            "anything",
        )
        self.assertEqual(code, 1)

    def test_deny_terms_from_a_file_stop_render(self):
        work = self.write_work()
        terms = self.tmp / "terms.txt"
        terms.write_text("# internal names\nTidepool\n", encoding="utf-8")
        code, out = run_cli(
            "render", "--work", str(work), "--root", str(self.repo), "--deny-terms", str(terms)
        )
        self.assertEqual(code, 1)
        self.assertIn("tidepool", out["errors"][0])

    def test_deny_terms_that_name_no_file_refuse_render(self):
        work = self.write_work()
        code, out = run_cli(
            "render", "--work", str(work), "--root", str(self.repo), "--deny-terms", "tidepool,reef"
        )
        self.assertEqual((code, out["ok"]), (2, False))
        self.assertIn("one term per line", out["errors"][0])

    def test_check_without_a_browser_reports_the_static_result(self):
        work = self.write_work()
        _, out = run_cli("render", "--work", str(work), "--root", str(self.repo))
        code, result = run_cli("check", "--html", out["html"], "--no-browser")
        self.assertEqual((code, result["ok"]), (0, True))
        saved = os.environ.get("UNDERSTAND_PR_CHROME")
        os.environ["UNDERSTAND_PR_CHROME"] = str(self.tmp / "no-chrome")
        self.addCleanup(
            lambda: (
                os.environ.pop("UNDERSTAND_PR_CHROME")
                if saved is None
                else os.environ.__setitem__("UNDERSTAND_PR_CHROME", saved)
            )
        )
        code, result = run_cli("check", "--html", out["html"])
        self.assertEqual(code, 1)
        self.assertIn("the self test did not report", result["browser"]["desktop"]["errors"])
