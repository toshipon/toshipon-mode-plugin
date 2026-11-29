"""Problems met on a first real project: a repository whose HEAD does not resolve, a registry
whose evidence names sre-harness documents, and the bundled claims example fed to the CLI."""

import subprocess

from support import EXAMPLES, ExplorerCase


class UnresolvableHead(ExplorerCase):
    """A bare mirror whose HEAD names a branch it does not have."""

    def setUp(self):
        super().setUp()
        self.index_synthetic()  # the index lives outside the repository, keyed by its path
        self.mirror = self.repo
        subprocess.run(
            ["git", "-C", str(self.repo), "symbolic-ref", "HEAD", "refs/heads/not-fetched"],
            check=True,
        )

    def test_check_says_that_head_is_what_does_not_resolve(self):
        refused = self.refused("check")
        self.assertIn("HEAD does not resolve to a commit", refused["error"])
        self.assertIn("--at-revision", refused["error"])

    def test_check_and_overview_take_the_revision_to_read_at(self):
        checked = self.ok("--at-revision", self.base, "check")
        self.assertEqual(checked["head"], self.base)
        self.assertTrue(self.ok("--at-revision", self.base, "overview"))

    def test_index_add_stamps_at_the_given_revision(self):
        entity = {
            "id": "PROP-max",
            "type": "property",
            "description": "最大受信回数",
            "source": {"locator": "git:infra/queue.tf#L5"},
            "rationale_recorded": True,
        }
        self.refused("index", "add", "--file", self.write("e.json", [entity]))
        self.ok(
            "--at-revision", self.base, "index", "add", "--file", self.write("e.json", [entity])
        )
        shown = self.ok("index", "show", "--type", "property", "--limit", "50")["entities"]
        stamped = {e["id"]: e for e in shown}["PROP-max"]
        self.assertEqual(stamped["source"]["revision"], self.base)

    def test_importing_a_registry_without_git_sources_needs_no_head(self):
        registry = RegistryEvidence.registry(self, 2)
        added = self.ok("index", "import-registry", "--decisions", self.write("d.json", registry))
        self.assertEqual(sorted(added["added"] + added["replaced"]), ["DEC-0001", "DEC-0002"])

    def test_a_revision_the_repository_does_not_have_is_refused(self):
        refused = self.refused("--at-revision", "0" * 40, "check")
        self.assertIn("is not a commit in the repository", refused["error"])
        self.assertIn(
            "revision must be a commit sha", self.refused("--at-revision", "main", "check")["error"]
        )


class RegistryEvidence(ExplorerCase):
    """`spec extract` writes evidence as <document id>#<section id>, not as a file at a commit."""

    def registry(self, count):
        return {
            "decisions": [
                {
                    "id": f"DEC-{number:04d}",
                    "title": f"決定 {number}",
                    "content": "",
                    "rationale": "理由あり",
                    "status": "approved",
                    "supersedes": [],
                    "evidence": [{"id": "E1", "ref": f"DOC-{number:04d}#S2", "quote": "決定"}],
                }
                for number in range(1, count + 1)
            ]
        }

    def test_document_evidence_becomes_a_doc_locator_not_a_missing_source(self):
        self.ok("index", "import-registry", "--decisions", self.write("d.json", self.registry(3)))
        entities = self.ok("index", "show", "--type", "decision")["entities"]
        self.assertEqual(
            [e["source"] for e in entities],
            [{"locator": f"doc:spec-document:DOC-000{n}/S2"} for n in (1, 2, 3)],
        )
        checked = self.ok("check")
        self.assertEqual(checked["findings"], [])
        self.assertEqual(checked["not_checked"], 3)  # read where the run keeps it, not here

    def test_check_counts_findings_by_kind_before_listing_them(self):
        registry = self.registry(2)
        for decision in registry["decisions"]:
            decision["evidence"] = [{"id": "E1", "ref": "llm-calls.jsonl#LC-0001"}]
        registry["decisions"][0]["rationale"] = ""
        self.ok("index", "import-registry", "--decisions", self.write("d.json", registry))
        checked = self.ok("check")
        self.assertEqual(checked["by_kind"], {"missing_rationale": 1, "no_source": 2})
        self.assertEqual(list(checked)[0], "by_kind")


class BundledClaimsExample(ExplorerCase):
    def bundled(self):
        text = (EXAMPLES / "claims.json").read_text(encoding="utf-8")
        return self.write(
            "bundled.json", text.replace("{{BASE}}", self.base).replace("{{HEAD}}", self.head)
        )

    def test_claims_check_reads_the_object_form_of_the_bundled_example(self):
        self.index_synthetic()
        self.change()
        report, _ = self.run_cli("claims", "check", "--file", self.bundled(), expect=1)
        _, expected = self.claims()
        self.assertEqual(len(report["results"]), len(expected))

    def test_an_object_without_a_claims_list_is_still_refused(self):
        refused = self.refused("claims", "check", "--file", self.write("c.json", {"note": "x"}))
        self.assertIn("claims must be a list", str(refused))
