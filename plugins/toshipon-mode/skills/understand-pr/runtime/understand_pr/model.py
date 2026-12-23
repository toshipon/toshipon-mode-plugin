"""The analysis an agent writes, checked against the bundle that collect fetched.

render refuses an analysis with any error here, so every page that exists has passed these checks:
every changed file is accounted for, every id that is referred to exists, every quote stands in its
source at the pinned revision, and every reason and alternative says whose words it is.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Iterable

ANALYSIS_SCHEMA = "understand-pr/analysis@3"
BUNDLE_SCHEMA = "understand-pr/bundle@1"

CLAIM_STATUSES = ("fact", "inference", "unknown")
# Whose words a reason or an alternative is: quoted from the author, guessed by the agent, or neither.
BASES = ("author", "inference", "unrecorded")
SEVERITIES = ("high", "medium", "low")
NODE_STATUSES = ("added", "changed", "removed", "same")
NODE_KINDS = ("component", "data", "file", "external", "actor", "control")
TEST_KINDS = ("claimed", "independent")
QUIZ_KINDS = ("explain", "choice")
IAC_AREAS = ("iam", "network", "data-protection", "availability", "destructive")
SIDES = ("head", "base")
MODES = ("author", "reviewer", "both")
MIN_QUOTE = 6

# Sections whose items carry an id that other parts may refer to, and the prefix it must have.
SECTIONS = {
    "claims": "c",
    "risks": "r",
    "decisions": "d",
    "scenarios": "s",
    "tests": "t",
    "open_items": "o",
    "checklist": "k",
    "quiz": "q",
}

# The overview a reader sees before anything else, in reading order.
SUMMARY_TEXTS = ("headline", "about", "problem", "change")

# Names that mean something only to a reader who already knows the repository. The list is short on
# purpose: it holds shapes that are never plain words, so a hit is a sentence to rewrite.
INTERNAL_NAMES = (
    re.compile(r"\bADR[- ]?\d+", re.IGNORECASE),
    re.compile(r"§\s*\d+(?:\.\d+)*"),
    re.compile(r"(?<![\w-])--[a-z][\w-]*"),
    re.compile(r"\b[A-Za-z0-9]+(?:_[A-Za-z0-9]+)+\b", re.ASCII),
    re.compile(r"[\w.-]+(?:/[\w.-]+)*/[\w-]+\.[a-z]{1,5}\b", re.ASCII),
)
PARENTHESES = re.compile(r"（[^（）]*）|\([^()]*\)")

ReadFile = Callable[[str, str], "str | None"]


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []

    def error(self, where: str, message: str) -> None:
        self.errors.append(f"{where}: {message}")


def _items(analysis: dict, section: str) -> list[dict]:
    value = analysis.get(section, [])
    return value if isinstance(value, list) else []


def _require_text(report: Report, where: str, item: dict, *keys: str) -> None:
    for key in keys:
        value = item.get(key)
        if not isinstance(value, str) or not value.strip():
            report.error(where, f"'{key}' must be non-empty text")


def internal_names(text: str, ids: set[str]) -> list[str]:
    """Internal names that carry the sentence. One added in parentheses is a gloss, and allowed."""
    plain = PARENTHESES.sub(" ", text)
    found = [match.group() for shape in INTERNAL_NAMES for match in shape.finditer(plain)]
    found += [word for word in re.findall(r"\b[a-z]\d+\b", plain, re.ASCII) if word in ids]
    return found


def _check_summary(report: Report, summary: dict, ids: dict[str, set[str]]) -> None:
    _require_text(report, "summary", summary, *SUMMARY_TEXTS)
    every = set().union(*ids.values())
    for key in SUMMARY_TEXTS:
        value = summary.get(key)
        for name in internal_names(value, every) if isinstance(value, str) else []:
            report.error(
                f"summary.{key}",
                f"{name!r} is a name only this repository knows; say what it does in plain words "
                "and keep the name in parentheses, if at all",
            )
    _check_refs(
        report, "summary", summary.get("review_decisions"), ids["decisions"], "review_decisions"
    )
    if not summary.get("review_decisions"):
        report.error(
            "summary", "'review_decisions' must name the decisions a reviewer should judge"
        )


def _check_refs(report: Report, where: str, refs: Any, known: set[str], key: str) -> None:
    if refs is None:
        return
    if not isinstance(refs, list):
        report.error(where, f"'{key}' must be a list of ids")
        return
    for ref in refs:
        if ref not in known:
            report.error(where, f"'{key}' refers to unknown id {ref!r}")


def _quote_in(quote: str, text: str) -> bool:
    return normalize(quote) in normalize(text)


def check_evidence(
    report: Report, where: str, evidence: dict, bundle: dict, read_file: ReadFile
) -> None:
    quote = evidence.get("quote")
    source = evidence.get("source", "file")
    if source == "check":
        names = {check.get("name") for check in bundle.get("checks", [])}
        if evidence.get("name") not in names:
            report.error(where, f"check {evidence.get('name')!r} is not among the PR's checks")
        return
    if not isinstance(quote, str) or len(normalize(quote)) < MIN_QUOTE:
        report.error(where, f"quote must be at least {MIN_QUOTE} characters")
        return
    if source == "pr-body":
        if not _quote_in(quote, bundle.get("body", "")):
            report.error(where, "quote is not in the PR description")
        return
    if source == "comment":
        bodies = {c.get("id"): c.get("body", "") for c in bundle.get("comments", [])}
        if evidence.get("id") not in bodies:
            report.error(where, f"comment {evidence.get('id')!r} is not a comment of this PR")
        elif not _quote_in(quote, bodies[evidence["id"]]):
            report.error(where, f"quote is not in comment {evidence['id']}")
        return
    if source == "commit":
        messages = {
            c.get("oid"): f"{c.get('headline', '')}\n{c.get('body', '')}"
            for c in bundle.get("commits", [])
        }
        if evidence.get("oid") not in messages:
            report.error(where, f"commit {evidence.get('oid')!r} is not a commit of this PR")
        elif not _quote_in(quote, messages[evidence["oid"]]):
            report.error(where, f"quote is not in the message of commit {evidence['oid'][:7]}")
        return
    if source != "file":
        report.error(where, f"unknown evidence source {source!r}")
        return
    side, path, lines = evidence.get("side"), evidence.get("path"), evidence.get("lines")
    if side not in SIDES:
        report.error(where, f"side must be one of {SIDES}")
        return
    if not isinstance(path, str) or not path:
        report.error(where, "path is missing")
        return
    text = read_file(bundle[side]["sha"], path)
    if text is None:
        report.error(where, f"{path} does not exist at {side} {bundle[side]['sha'][:7]}")
        return
    file_lines = text.splitlines()
    if (
        not isinstance(lines, list)
        or len(lines) != 2
        or not all(isinstance(n, int) for n in lines)
        or not 1 <= lines[0] <= lines[1] <= len(file_lines)
    ):
        report.error(where, f"lines must be [start, end] within 1..{len(file_lines)} of {path}")
        return
    if not _quote_in(quote, "\n".join(file_lines[lines[0] - 1 : lines[1]])):
        report.error(where, f"quote is not in {path}#L{lines[0]}-L{lines[1]} at {side}")


def _check_claims(report: Report, analysis: dict, bundle: dict, read_file: ReadFile) -> None:
    for index, claim in enumerate(_items(analysis, "claims")):
        where = f"claims[{index}] {claim.get('id')}"
        _require_text(report, where, claim, "text")
        status = claim.get("status")
        if status not in CLAIM_STATUSES:
            report.error(where, f"status must be one of {CLAIM_STATUSES}")
        evidence = claim.get("evidence", [])
        if not isinstance(evidence, list):
            report.error(where, "evidence must be a list")
            evidence = []
        if status == "fact" and not evidence:
            report.error(where, "a fact needs at least one evidence")
        if status == "unknown":
            _require_text(report, where, claim, "searched")
        for position, item in enumerate(evidence):
            if not isinstance(item, dict):
                report.error(f"{where} evidence[{position}]", "must be an object")
                continue
            check_evidence(report, f"{where} evidence[{position}]", item, bundle, read_file)


def _check_basis(
    report: Report,
    where: str,
    item: dict,
    required: tuple[str, ...],
    optional: tuple[str, ...],
    bundle: dict,
    read_file: ReadFile,
) -> None:
    """A reason or an alternative: the author's words are quoted, a guess is not dressed as them.

    `required` is the text it must hold unless nothing is recorded. `optional` is text the author's
    record may lack.
    """
    basis = item.get("basis")
    if basis not in BASES:
        report.error(where, f"basis must be one of {BASES}")
        return
    evidence = item.get("evidence") or []
    if not isinstance(evidence, list):
        report.error(where, "evidence must be a list")
        return
    if basis != "author" and evidence:
        report.error(
            where,
            "only the author's record carries evidence; put what a guess rests on in 'claims'",
        )
    if basis == "unrecorded":
        _require_text(report, where, item, "searched")
        for key in required + optional:
            if item.get(key):
                report.error(where, f"'{key}' must be left out when nothing is recorded")
        return
    _require_text(report, where, item, *required)
    if basis == "inference":
        _require_text(report, where, item, *optional)
        return
    if not evidence:
        report.error(where, "the author's record must be quoted in 'evidence'")
    for position, entry in enumerate(evidence):
        at = f"{where} evidence[{position}]"
        if not isinstance(entry, dict):
            report.error(at, "must be an object")
        elif entry.get("source") == "check":
            report.error(at, "a CI check holds no words of the author")
        else:
            check_evidence(report, at, entry, bundle, read_file)


def _check_decisions(
    report: Report, analysis: dict, bundle: dict, claims: set[str], read_file: ReadFile
) -> None:
    for index, decision in enumerate(_items(analysis, "decisions")):
        where = f"decisions[{index}] {decision.get('id')}"
        _require_text(report, where, decision, "title", "chosen")
        why = decision.get("why")
        if isinstance(why, dict):
            _check_basis(report, f"{where} why", why, ("text",), (), bundle, read_file)
        else:
            report.error(where, f"'why' must be an object with a basis, one of {BASES}")
        alternatives = decision.get("alternatives")
        if not isinstance(alternatives, list) or not alternatives:
            report.error(where, "name at least one alternative, or say that none is recorded")
            alternatives = []
        for position, alt in enumerate(alternatives):
            at = f"{where} alternatives[{position}]"
            if not isinstance(alt, dict):
                report.error(at, "must be an object")
                continue
            _check_basis(report, at, alt, ("option",), ("tradeoff",), bundle, read_file)
            if alt.get("basis") == "unrecorded" and len(alternatives) > 1:
                report.error(at, "'unrecorded' stands alone, not beside other alternatives")
        _check_refs(report, where, decision.get("claims"), claims, "claims")


def _check_diagram(report: Report, analysis: dict, claims: set[str]) -> set[str]:
    diagram = analysis.get("diagram")
    if not isinstance(diagram, dict):
        report.error("diagram", "must be an object with nodes and edges")
        return set()
    nodes = diagram.get("nodes", [])
    ids: set[str] = set()
    for index, node in enumerate(nodes):
        where = f"diagram.nodes[{index}] {node.get('id')}"
        _require_text(report, where, node, "id", "label", "detail")
        if node.get("id") in ids:
            report.error(where, "duplicate node id")
        ids.add(node.get("id"))
        if node.get("status") not in NODE_STATUSES:
            report.error(where, f"status must be one of {NODE_STATUSES}")
        if node.get("kind") not in NODE_KINDS:
            report.error(where, f"kind must be one of {NODE_KINDS}")
        if not isinstance(node.get("layer"), int) or node["layer"] < 0:
            report.error(where, "layer must be a non-negative integer column")
        _check_refs(report, where, node.get("claims"), claims, "claims")
    for index, edge in enumerate(diagram.get("edges", [])):
        where = f"diagram.edges[{index}]"
        for end in ("from", "to"):
            if edge.get(end) not in ids:
                report.error(where, f"'{end}' refers to unknown node {edge.get(end)!r}")
        if edge.get("status", "same") not in NODE_STATUSES:
            report.error(where, f"status must be one of {NODE_STATUSES}")
    return ids


def _check_files(report: Report, analysis: dict, bundle: dict, known: set[str]) -> None:
    changed = [f["path"] for f in bundle.get("files", [])]
    seen: dict[str, int] = {}
    for index, entry in enumerate(_items(analysis, "files")):
        where = f"files[{index}] {entry.get('path')}"
        path = entry.get("path")
        if not isinstance(path, str) or path not in changed:
            report.error(where, "is not a file this PR changes")
            continue
        seen[path] = seen.get(path, 0) + 1
        _require_text(report, where, entry, "role")
        covered = entry.get("covered_by") or []
        if covered:
            _check_refs(report, where, covered, known, "covered_by")
        else:
            _require_text(report, where, entry, "uncovered_reason")
    for path in changed:
        if path not in seen:
            report.error("files", f"{path} is changed by the PR but not listed")
        elif seen[path] > 1:
            report.error("files", f"{path} is listed {seen[path]} times")


def _check_quiz(report: Report, analysis: dict, claims: set[str]) -> None:
    for index, item in enumerate(_items(analysis, "quiz")):
        where = f"quiz[{index}] {item.get('id')}"
        _require_text(report, where, item, "question", "rationale")
        kind = item.get("kind")
        if kind not in QUIZ_KINDS:
            report.error(where, f"kind must be one of {QUIZ_KINDS}")
        _check_refs(report, where, item.get("claims"), claims, "claims")
        if not item.get("claims"):
            report.error(where, "a question must rest on at least one claim")
        if kind == "choice":
            choices = item.get("choices")
            if not isinstance(choices, list) or len(choices) < 2:
                report.error(where, "a choice question needs at least two choices")
                continue
            if sum(1 for c in choices if c.get("correct")) != 1:
                report.error(where, "exactly one choice must be correct")
            for position, choice in enumerate(choices):
                _require_text(report, f"{where} choices[{position}]", choice, "text", "feedback")
        if kind == "explain":
            rubric = item.get("rubric")
            if not isinstance(rubric, list) or not rubric:
                report.error(where, "an explain question needs a rubric of points")
                continue
            for position, point in enumerate(rubric):
                _require_text(report, f"{where} rubric[{position}]", point, "point", "if_missing")
                _check_refs(
                    report, f"{where} rubric[{position}]", point.get("claims"), claims, "claims"
                )


def collect_ids(analysis: dict, report: Report) -> dict[str, set[str]]:
    ids: dict[str, set[str]] = {}
    for section, prefix in SECTIONS.items():
        found: set[str] = set()
        for index, item in enumerate(_items(analysis, section)):
            item_id = item.get("id") if isinstance(item, dict) else None
            if not isinstance(item_id, str) or not item_id.startswith(prefix):
                report.error(f"{section}[{index}]", f"id must be text starting with '{prefix}'")
                continue
            if item_id in found:
                report.error(f"{section}[{index}]", f"duplicate id {item_id}")
            found.add(item_id)
        ids[section] = found
    return ids


def validate(analysis: dict, bundle: dict, read_file: ReadFile) -> list[str]:
    report = Report()
    if analysis.get("schema") != ANALYSIS_SCHEMA:
        report.error("schema", f"must be {ANALYSIS_SCHEMA!r}")
    if bundle.get("schema") != BUNDLE_SCHEMA:
        report.error("bundle", f"schema must be {BUNDLE_SCHEMA!r}")
    pr = analysis.get("pr", {})
    if pr.get("repo") != bundle.get("repo") or pr.get("number") != bundle.get("number"):
        report.error("pr", f"is not {bundle.get('repo')}#{bundle.get('number')} of the bundle")
    if pr.get("head") != bundle.get("head", {}).get("sha"):
        report.error("pr.head", "differs from the head the bundle was collected at; collect again")

    ids = collect_ids(analysis, report)
    claims = ids["claims"]
    _check_claims(report, analysis, bundle, read_file)
    nodes = _check_diagram(report, analysis, claims)

    _check_summary(report, analysis.get("summary", {}), ids)

    for index, risk in enumerate(_items(analysis, "risks")):
        where = f"risks[{index}] {risk.get('id')}"
        _require_text(report, where, risk, "title", "detail")
        if risk.get("severity") not in SEVERITIES:
            report.error(where, f"severity must be one of {SEVERITIES}")
        _check_refs(report, where, risk.get("claims"), claims, "claims")
    if not _items(analysis, "risks"):
        report.error("risks", "list the main risks, or one low risk that says why there is none")

    _check_decisions(report, analysis, bundle, claims, read_file)

    for index, scenario in enumerate(_items(analysis, "scenarios")):
        where = f"scenarios[{index}] {scenario.get('id')}"
        _require_text(report, where, scenario, "title", "trigger", "before", "after")
        _check_refs(report, where, scenario.get("affected"), nodes, "affected")
        _check_refs(report, where, scenario.get("claims"), claims, "claims")

    for index, test in enumerate(_items(analysis, "tests")):
        where = f"tests[{index}] {test.get('id')}"
        _require_text(report, where, test, "title", "result")
        kind = test.get("kind")
        if kind not in TEST_KINDS:
            report.error(where, f"kind must be one of {TEST_KINDS}")
        if kind == "independent":
            _require_text(report, where, test, "command", "ran_at")
        if kind == "claimed" and not test.get("claims"):
            report.error(where, "a claimed result must cite where the PR claims it")
        _check_refs(report, where, test.get("claims"), claims, "claims")

    for index, item in enumerate(_items(analysis, "open_items")):
        where = f"open_items[{index}] {item.get('id')}"
        _require_text(report, where, item, "title", "detail")
        _check_refs(report, where, item.get("claims"), claims, "claims")

    migration = analysis.get("migration")
    if not isinstance(migration, dict):
        report.error("migration", "must say how the change is rolled out and rolled back")
    else:
        _require_text(report, "migration", migration, "forward", "rollback")
        _check_refs(report, "migration", migration.get("claims"), claims, "claims")

    iac = analysis.get("iac")
    if not isinstance(iac, dict):
        report.error("iac", "must be an object: {applies: false, reason} or {applies: true, areas}")
    elif iac.get("applies"):
        areas = {a.get("area"): a for a in iac.get("areas", [])}
        for area in IAC_AREAS:
            if area not in areas:
                report.error("iac", f"area {area!r} is missing")
            else:
                _require_text(report, f"iac.{area}", areas[area], "finding")
                _check_refs(report, f"iac.{area}", areas[area].get("claims"), claims, "claims")
    else:
        _require_text(report, "iac", iac, "reason")

    every = set().union(*ids.values()) | nodes
    for index, item in enumerate(_items(analysis, "checklist")):
        where = f"checklist[{index}] {item.get('id')}"
        _require_text(report, where, item, "text")
        _check_refs(report, where, item.get("refs"), every, "refs")

    _check_quiz(report, analysis, claims)
    _check_files(report, analysis, bundle, every)

    for index, item in enumerate(analysis.get("unavailable", [])):
        _require_text(report, f"unavailable[{index}]", item, "what", "why")
    return report.errors


def uncovered(analysis: dict) -> list[str]:
    return [f["path"] for f in _items(analysis, "files") if not f.get("covered_by")]


def iter_strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from iter_strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from iter_strings(item)
