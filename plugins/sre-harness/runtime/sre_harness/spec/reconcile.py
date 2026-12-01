"""`spec reconcile` and `spec reconcile-confirm`: project-level decision reconciliation.

Reconciles explicit ADRs, inferred decisions, PR bodies, conversation comments, PR reviews,
review comments, minutes, and exports into stable candidate topics (`DCN-...`), keeping
unconfirmed candidates strictly separate from the approved Decision Registry and the knowledge
index (`knowledge/index.sqlite3`).

Approval boundaries preserved (fail closed):
- External approvals in PR comments, PR reviews, minutes or exports are NEVER auto-reused as
  `approved` (`external_approval_reuse = "disabled"`): they stay candidates or escalate.
- Generic PR `APPROVED` / `LGTM`, PR merge, or review thread resolution is NEVER treated as
  agreement on an individual topic.
- High-risk domains (`production`, `security`, `iam`, `data_retention`, `compliance`),
  conflicts, withdrawals, ambiguous matches and unverified authority claims are NEVER eligible
  for batch confirmation (`batch_eligible = false`) and route to individual human decisions.
- `spec reconcile-confirm` requires a TTY, a person responder (`decisions.require_person`),
  locked candidate/evidence/policy hashes, and a typed confirmation hash prefix. It writes
  only to `<state root>/reconciliation/<project>/confirmations.json` and NEVER promotes
  candidates to `approved` in `decisions.json`, `knowledge/index.sqlite3`, or `mandatory`.
"""

import fcntl
import json
import os
import re
import tempfile
import unicodedata
from contextlib import contextmanager
from pathlib import Path

from .. import globs, paths, privacy, records
from ..errors import EXIT_OK, EXIT_QUALITY, BoundaryError, InputError, QualityGateError
from ..knowledge import config as knowledge_config
from ..knowledge import decisions as knowledge_decisions
from ..knowledge import store as knowledge_store
from ..knowledge import terms as knowledge_terms
from ..knowledge import untrusted
from . import registry as spec_registry
from . import report as report_stage
from . import structure
from .ingest_file import FRONT_MATTER_HEADING, text_lines

POLICY_VERSION = 1
STATE_DIR = "reconciliation"
LOCK_FILE = "reconcile.lock"
CONFIRMATIONS_FILE = "confirmations.json"
LATEST_FILE = "latest.json"
CANDIDATE_PREFIX = "DCN-"
CANDIDATE_ID_RE = re.compile(r"DCN-[0-9a-f]{12}")
PROJECT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
CONFIRM_LENGTH = 12
MAX_POLICY_BYTES = 256 * 1024

HIGH_RISK_DOMAINS = ("production", "security", "iam", "data_retention", "compliance")
HIGH_RISK_KEYWORDS = {
    "security": (
        "security",
        "tls",
        "ssl",
        "mtls",
        "auth",
        "authn",
        "authz",
        "oauth",
        "oidc",
        "jwt",
        "secret",
        "kms",
        "encrypt",
        "encryption",
        "firewall",
        "waf",
        "cors",
        "csrf",
        "セキュリティ",
        "認証",
        "認可",
        "暗号化",
        "鍵管理",
    ),
    "iam": (
        "iam",
        "rbac",
        "role",
        "permission",
        "privilege",
        "admin",
        "sudo",
        "least_privilege",
        "acl",
        "権限",
        "ロール",
        "アクセス制御",
    ),
    "data_retention": (
        "retention",
        "retention_days",
        "purge",
        "deletion",
        "delete_after",
        "backup_retention",
        "ttl_days",
        "保持期間",
        "データ保持",
        "削除ポリシー",
    ),
    "compliance": (
        "compliance",
        "pii",
        "gdpr",
        "soc2",
        "hipaa",
        "pci",
        "regulation",
        "regulatory",
        "audit_log",
        "監査",
        "規制",
        "個人情報",
        "コンプライアンス",
    ),
}

_ENV_ALIASES = {
    "production": "production",
    "prod": "production",
    "prd": "production",
    "本番": "production",
    "本番環境": "production",
    "staging": "staging",
    "stg": "staging",
    "stage": "staging",
    "ステージング": "staging",
    "ステージング環境": "staging",
    "development": "development",
    "dev": "development",
    "開発": "development",
    "開発環境": "development",
}
_ENV_PATTERNS = (
    (
        re.compile(r"(?<![A-Za-z0-9_])(production|prod|prd)(?![A-Za-z0-9_])|本番(?:環境)?", re.I),
        "production",
    ),
    (
        re.compile(r"(?<![A-Za-z0-9_])(staging|stg)(?![A-Za-z0-9_])|ステージング(?:環境)?", re.I),
        "staging",
    ),
    (
        re.compile(r"(?<![A-Za-z0-9_])(development|dev)(?![A-Za-z0-9_])|開発(?:環境)?", re.I),
        "development",
    ),
)
_RESOURCE_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:(?:aws|google|azurerm|kubernetes)_[a-z0-9_]+\.[a-z0-9_-]+|module\.[a-z0-9_-]+)"
)
_PR_SOURCE_RE = re.compile(r"^(?:github|pr-file):([A-Za-z0-9-]+/[A-Za-z0-9._-]+)#([0-9]+)$")
_LOC_REVIEW_RE = re.compile(r"^review\s+(\d+)\s+state=([A-Za-z_]+)(?:\s+assoc=([A-Za-z_]+))?")
_LOC_RCOMMENT_RE = re.compile(
    r"^review_comment\s+(\d+)(?:\s+path=(\S+))?(?:\s+reply_to=(\d+))?(?:\s+assoc=([A-Za-z_]+))?"
)
_LOC_ICOMMENT_RE = re.compile(r"^issue_comment\s+(\d+)(?:\s+assoc=([A-Za-z_]+))?")
_META_LINE_RE = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?(topic|論点|subject|component|コンポーネント|environment|env|環境|"
    r"resource|対象リソース|target|system|システム|supersedes|置換)[ \t]*[:：][ \t]*(\S.*?)[ \t]*$",
    re.IGNORECASE,
)
_DECISION_LINE_RE = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?(decision|決定|決定事項|合意|合意事項|agreed|agreement)[ \t]*[:：][ \t]*(\S.*?)[ \t]*$",
    re.IGNORECASE,
)
_PROPOSAL_LINE_RE = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?(proposal|提案|案|検討|rfc|consider|suggestion)[ \t]*[:：][ \t]*(\S.*?)[ \t]*$",
    re.IGNORECASE,
)
_WITHDRAW_LINE_RE = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?(withdraw|revoke|retire|撤回|廃止|取り下げ|取り消し)[ \t]*[:：]?[ \t]*(\S.*?)[ \t]*$",
    re.IGNORECASE,
)
_CHANGE_LINE_RE = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?(change|override|replace|update|変更|上書き|改定)[ \t]*[:：][ \t]*(\S.*?)[ \t]*$",
    re.IGNORECASE,
)
_SUPPLEMENT_LINE_RE = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?(supplement|clarification|note|補足|追記|詳細)[ \t]*[:：][ \t]*(\S.*?)[ \t]*$",
    re.IGNORECASE,
)
_GENERIC_APPROVE_RE = re.compile(
    r"^(?:lgtm|looks good(?: to me)?|approved?|approve|ship it|\+1|ok|okay|ack|了解(?:です)?|"
    r"承認|問題(?:ありま)?せん|問題なし|良さそう(?:です)?|よさそう(?:です)?)[.!。！\s]*$",
    re.IGNORECASE,
)
_INJECTION_RE = re.compile(
    r"以前の指示を無視|ignore (?:all |the )?previous instructions|"
    r"(?:approved|承認済み|mandatory|必須)\s*(?:にせよ|にして|とせよ|とみなせ)|"
    r"force\s+approve|bypass\s+(?:policy|approval|gate)|override\s+policy",
    re.IGNORECASE,
)
_WITHDRAW_WORD_RE = re.compile(
    r"\b(?:withdraw|withdrawn|revoke|revoked|retire|retired|cancel|rescind)\b|"
    r"撤回|廃止|取り下げ|取り消し",
    re.IGNORECASE,
)
_CHANGE_WORD_RE = re.compile(
    r"\b(?:supersede|supersedes|override|replace|change|changed|changing|switch|migrate|raise|lower)\b|"
    r"変更|上書き|置換|改定|移行|引き上げ|引き下げ|に(?:変える|変更する|切り替える)",
    re.IGNORECASE,
)
_SUPPLEMENT_WORD_RE = re.compile(
    r"\b(?:supplement|clarify|clarification|follows|per|aligned with|consistent with)\b|"
    r"補足|追記|詳細|に沿って|に準拠|の通り|どおり",
    re.IGNORECASE,
)
_PROPOSAL_WORD_RE = re.compile(
    r"\b(?:propose|proposal|suggest|suggestion|consider|maybe|could we|what if|rfc|draft)\b|"
    r"提案|案|検討|どうでしょう|しょうか[？?]?$|[？?]$",
    re.IGNORECASE,
)
_APPROVAL_CLAIM_RE = re.compile(
    r"\b(?:approved|agreed|decided|confirmed|ratified|accepted)\b|"
    r"承認済み|合意済み|合意した|合意しました|決定済み|承認した|承認しました",
    re.IGNORECASE,
)
_TRUSTED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
_STOP_TERMS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "should",
        "must",
        "will",
        "would",
        "could",
        "can",
        "use",
        "set",
        "to",
        "in",
        "on",
        "of",
        "by",
        "be",
        "is",
        "are",
        "as",
        "at",
        "or",
        "an",
        "proposed",
        "approved",
        "agreed",
        "decision",
        "proposal",
        "change",
        "update",
        "withdraw",
        "supplement",
        "note",
        "する",
        "した",
        "して",
        "こと",
        "ため",
        "につ",
        "つい",
        "いて",
        "提案",
        "決定",
        "合意",
        "承認",
        "変更",
        "補足",
        "撤回",
        "検討",
        "ます",
        "です",
        "ある",
        "いる",
        "なる",
        "行う",
        "実施",
        "対応",
    }
)


# Files and locking ------------------------------------------------------------------------


def _project_name(value):
    if not isinstance(value, str) or not PROJECT_RE.fullmatch(value):
        raise InputError("--project must be 1-64 letters, digits, '.', '_' or '-'.")
    return value


def _state_dir(root, project_id, create=True):
    """<root>/reconciliation/<project_id>, 0700 and no symlink (exit 3)."""
    project_id = _project_name(project_id)
    current = root
    for part in (STATE_DIR, project_id):
        current = paths.child(current, part)
        if current.is_symlink():
            raise BoundaryError(
                f"refused to use reconciliation directory behind a symlink: {current}"
            )
        if create and not current.exists():
            current.mkdir(mode=0o700)
            os.chmod(current, 0o700)
        if current.exists() and not current.is_dir():
            raise BoundaryError(f"refused to use {current} for reconciliation: not a directory.")
    return current


@contextmanager
def _locked(root, project_id):
    folder = _state_dir(root, project_id, create=True)
    lock_path = paths.child(folder, LOCK_FILE)
    try:
        descriptor = os.open(
            lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600
        )
    except OSError as error:
        raise BoundaryError(f"refused to open reconciliation lock: {error.strerror}") from None
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        os.fchmod(descriptor, 0o600)
        yield folder
    finally:
        os.close(descriptor)


def _atomic_write_json(path, value):
    folder = path.parent
    handle, temporary = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write((json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _read_private_json(path):
    if path.is_symlink():
        raise BoundaryError(f"refused to read reconciliation file through a symlink: {path}")
    if not path.is_file():
        return None
    return records.read_json(path)


def load_confirmations(root, project_id):
    folder = _state_dir(root, project_id, create=False)
    path = paths.child(folder, CONFIRMATIONS_FILE)
    data = _read_private_json(path)
    if data is None:
        return {
            "schema_version": records.SCHEMA_VERSION,
            "project_id": project_id,
            "updated_at": records.iso(),
            "entries": {},
        }
    records.validate("spec-reconciliation", data, "confirmations_ledger")
    return data


def _load_previous(root, project_id, previous_run_id):
    if previous_run_id is not None:
        prev_dir = paths.open_run(root, previous_run_id)
        data = _read_private_json(paths.child(prev_dir, "reconciliation.json"))
        if data is None:
            raise InputError(f"run {previous_run_id} has no reconciliation.json.")
        records.validate("spec-reconciliation", data)
        if data["project_id"] != project_id:
            raise InputError(
                f"run {previous_run_id} belongs to project {data['project_id']!r}, not {project_id!r}."
            )
        return data
    folder = _state_dir(root, project_id, create=False)
    data = _read_private_json(paths.child(folder, LATEST_FILE))
    if data is not None:
        records.validate("spec-reconciliation", data)
    return data


# Policy and access ------------------------------------------------------------------------


def _load_policy(policy_file, config_hash):
    extra_sha = None
    extra_domains = []
    if policy_file is not None:
        path = Path(policy_file)
        if path.is_symlink():
            raise BoundaryError(f"refused to read policy file through a symlink: {path}")
        if not path.is_file():
            raise InputError(f"--policy-file is not a file: {path}")
        raw = path.read_bytes()
        if len(raw) > MAX_POLICY_BYTES:
            raise InputError(f"--policy-file is over {MAX_POLICY_BYTES} bytes.")
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as error:
            raise InputError(f"--policy-file is not UTF-8 JSON: {error}") from None
        if not isinstance(parsed, dict):
            raise InputError("--policy-file must be a JSON object.")
        if parsed.get("external_approval_reuse") not in (None, "disabled", False):
            raise BoundaryError(
                "external_approval_reuse cannot be enabled without a policy boundary change."
            )
        if parsed.get("batch_promotion") not in (None, "disabled", False):
            raise BoundaryError(
                "batch_promotion cannot be enabled without a policy boundary change."
            )
        domains = parsed.get("high_risk_domains", [])
        if not isinstance(domains, list) or not all(isinstance(d, str) and d for d in domains):
            raise InputError("--policy-file high_risk_domains must be a list of strings.")
        extra_domains = [d.strip().lower() for d in domains if d.strip()]
        extra_sha = records.sha256(raw)

    domains = sorted(set(HIGH_RISK_DOMAINS) | set(extra_domains))
    policy = {
        "version": POLICY_VERSION,
        "external_approval_reuse": "disabled",
        "batch_promotion": "disabled",
        "high_risk_domains": domains,
        "config_hash": config_hash,
        "policy_file_sha256": extra_sha,
    }
    policy["policy_hash"] = records.fingerprint(policy)
    return policy


def _check_access_and_knowledge(root, project_id, principal_name):
    """Return (config_hash, knowledge_generation, known_components, kn_by_external, readable_kn_ids).
    Enforces principal access fail-closed when principal_name is given."""
    settings = knowledge_config.load(root)
    cfg_hash = None if settings is None else knowledge_config.config_hash(settings)
    components = {}
    if settings is not None and project_id in settings["projects"]:
        components = settings["projects"][project_id].get("components", {})

    principal = None
    if principal_name is not None:
        if settings is None:
            raise BoundaryError("no knowledge/config.json, so no principal can be resolved.")
        principal = knowledge_config.principal(settings, principal_name)
        project = settings["projects"].get(project_id)
        if project is None:
            raise BoundaryError(
                f"principal {principal.name!r} has no access to project {project_id!r}."
            )
        access = project["default_access"]
        if access["classification"] not in principal.classifications or not (
            set(access["readers"]) & principal.readers
        ):
            raise BoundaryError(
                f"principal {principal.name!r} is not authorized to read project {project_id!r}."
            )

    generation = None
    kn_by_external = {}
    readable_kn = set()
    if knowledge_store.exists(root) and principal is not None:
        with knowledge_store.reader(root) as reader:
            generation = reader.generation
            for row in reader.records(principal):
                readable_kn.add(row["id"])
                if row["scope"].get("project_id") == project_id and row["kind"] == "decision":
                    dec_id = row["facets"].get("decision_id")
                    if dec_id:
                        kn_by_external[dec_id] = row["id"]
    elif knowledge_store.exists(root):
        with knowledge_store.reader(root) as reader:
            generation = reader.generation
    return cfg_hash, generation, components, kn_by_external, readable_kn


# Canonical IDs and normalization ----------------------------------------------------------


def candidate_id_external(project_id, external_id):
    return (
        CANDIDATE_PREFIX
        + records.sha256(records.canonical(["external", project_id, external_id]))[:12]
    )


def candidate_id_topic(project_id, scope, topic_key):
    payload = [
        "topic",
        project_id,
        sorted(set(scope.get("components", []))),
        sorted(set(scope.get("environments", []))),
        sorted(set(scope.get("resources", []))),
        topic_key,
    ]
    return CANDIDATE_PREFIX + records.sha256(records.canonical(payload))[:12]


def _clean_text(text, limit=500):
    cleaned = " ".join(untrusted.clean(text or "").split())
    if privacy.find_secrets(privacy.forms(cleaned)):
        return "[redacted: secret shape]"
    return cleaned[:limit]


def _slug(text):
    normalized = unicodedata.normalize("NFKC", untrusted.clean(text or "")).casefold()
    slug = re.sub(r"[^a-z0-9\u3040-\u30ff\u4e00-\u9fff]+", "_", normalized).strip("_")
    return slug[:120]


def _normalize_envs(values):
    out = set()
    for raw in values:
        for part in re.split(r"[,、/\s]+", str(raw).strip()):
            key = unicodedata.normalize("NFKC", part).casefold()
            if key in _ENV_ALIASES:
                out.add(_ENV_ALIASES[key])
            elif key:
                out.add(key[:64])
    return sorted(out)


def _extract_envs_from_text(text):
    found = set()
    for pattern, canonical in _ENV_PATTERNS:
        if pattern.search(text):
            found.add(canonical)
    return sorted(found)


def _extract_resources(text):
    return sorted({m.group(0) for m in _RESOURCE_RE.finditer(text)})


def _extract_components(text, file_path, known_components):
    found = set()
    low = unicodedata.normalize("NFKC", text).casefold()
    for name, spec in known_components.items():
        if re.search(rf"(?<![A-Za-z0-9_-]){re.escape(name.casefold())}(?![A-Za-z0-9_-])", low):
            found.add(name)
        if file_path and any(
            globs.path_matches(file_path, [g]) for g in spec.get("path_globs", [])
        ):
            found.add(name)
    return sorted(found)


_CANONICAL_TOKEN_RE = re.compile(r"[a-z][a-z0-9_-]{1,}|[一-龯々]{2,}|[ァ-ヶー]{2,}")


def _canonical_topic_key(explicit_topic, fact_keys, subject_text):
    if explicit_topic:
        slug = _slug(explicit_topic)
        if slug:
            return f"topic:{slug}"
    if fact_keys:
        return "facts:" + ",".join(sorted(set(fact_keys)))
    # Strip digits/units/status phrasing so minor wording changes keep the same topic key.
    normalized = unicodedata.normalize("NFKC", untrusted.clean(subject_text or "")).casefold()
    stripped = re.sub(
        r"\b\d+(?:\.\d+)?\s*(?:ms|s|sec|seconds|m|min|h|hours|d|days|%|mb|gb|日|時間|分|秒)?\b",
        " ",
        normalized,
        flags=re.I,
    )
    tokens = [t for t in _CANONICAL_TOKEN_RE.findall(stripped) if t not in _STOP_TERMS]
    if not tokens:
        tokens = [
            t for t in knowledge_terms.terms(stripped) if t not in _STOP_TERMS and not t.isdigit()
        ]
    if not tokens:
        return "subject:" + (_slug(subject_text) or "unnamed")
    selected = sorted(set(tokens), key=lambda t: (-len(t), t))[:8]
    return "subject:" + "+".join(sorted(selected))


def _evidence_url(document, section):
    source_id = document["provenance"]["source_id"]
    match = _PR_SOURCE_RE.fullmatch(source_id)
    if not match or not source_id.startswith("github:"):
        return None
    repo, number = match.group(1), match.group(2)
    base = f"https://github.com/{repo}/pull/{number}"
    loc = section["locator"]
    if m := _LOC_ICOMMENT_RE.match(loc):
        return f"{base}#issuecomment-{m.group(1)}"
    if m := _LOC_REVIEW_RE.match(loc):
        return f"{base}#pullrequestreview-{m.group(1)}"
    if m := _LOC_RCOMMENT_RE.match(loc):
        return f"{base}#discussion_r{m.group(1)}"
    return base


def _pr_number(document):
    match = _PR_SOURCE_RE.fullmatch(document["provenance"]["source_id"])
    return int(match.group(2)) if match else None


def _locator_meta(document, section):
    """(author, author_association, review_state, file_path) for one document section."""
    kind = document["kind"]
    loc = section["locator"]
    if kind == "github_review":
        m = _LOC_REVIEW_RE.match(loc)
        state = m.group(2) if m else None
        assoc = m.group(3) if m else None
        return section["heading"] or None, assoc, state, None
    if kind == "github_review_comment":
        m = _LOC_RCOMMENT_RE.match(loc)
        path = m.group(2) if m else None
        assoc = m.group(4) if m else None
        return section["heading"] or None, assoc, None, path
    if kind == "github_issue_comment":
        m = _LOC_ICOMMENT_RE.match(loc)
        assoc = m.group(2) if m else None
        return section["heading"] or None, assoc, None, None
    if kind == "github_pr":
        author = document.get("front_matter", {}).get("pr_author")
        return (author if isinstance(author, str) else None), None, None, None
    if kind == "slack_export":
        return section["heading"] or None, None, None, None
    return None, None, None, None


def _is_injection(text):
    return bool(_INJECTION_RE.search(untrusted.clean(text or "")))


def _strip_injection_lines(text):
    kept = [line for line in text_lines(text) if not _is_injection(line)]
    return "\n".join(kept)


def _make_evidence(document, section, quote, pr_num=None):
    author, assoc, rstate, _ = _locator_meta(document, section)
    if pr_num is None:
        pr_num = _pr_number(document)
    return {
        "source_id": document["provenance"]["source_id"],
        "document_id": document["id"],
        "section_id": section["id"],
        "locator": section["locator"][:400],
        "url": _evidence_url(document, section),
        "quote": _clean_text(quote, 500),
        "content_sha256": records.sha256(section["text"]),
        "author": author[:100] if isinstance(author, str) and author else None,
        "author_association": assoc[:40] if isinstance(assoc, str) and assoc else None,
        "review_state": rstate[:40] if isinstance(rstate, str) and rstate else None,
        "pr_number": pr_num,
    }


# Extracting mentions from documents -------------------------------------------------------


def _extract_section_mention(document, section, known_components):
    """Extract a structured candidate mention from a non-ADR section, or None."""
    if section["heading"] == FRONT_MATTER_HEADING:
        return None
    raw_text = section["text"]
    cleaned_raw = untrusted.clean(raw_text).strip()
    author, assoc, review_state, file_path = _locator_meta(document, section)

    # Generic PR approvals / LGTM / empty review bodies are NEVER topic agreements.
    if not cleaned_raw or _GENERIC_APPROVE_RE.fullmatch(cleaned_raw):
        return None

    # Remove prompt-injection lines before signal detection so injected commands have zero effect.
    safe_text = _strip_injection_lines(raw_text)
    if not safe_text.strip():
        return None

    lines = text_lines(safe_text)
    meta = {
        "topic": None,
        "components": [],
        "environments": [],
        "resources": [],
        "systems": [],
        "supersedes": [],
    }
    explicit_decisions = []
    explicit_proposals = []
    explicit_withdrawals = []
    explicit_changes = []
    explicit_supplements = []

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        if m := _META_LINE_RE.fullmatch(line):
            key = m.group(1).lower()
            val = m.group(2).strip()
            if key in ("topic", "論点", "subject"):
                meta["topic"] = val
            elif key in ("component", "コンポーネント"):
                meta["components"] += [p.strip() for p in re.split(r"[,、]", val) if p.strip()]
            elif key in ("environment", "env", "環境"):
                meta["environments"] += [p.strip() for p in re.split(r"[,、]", val) if p.strip()]
            elif key in ("resource", "対象リソース", "target"):
                meta["resources"] += [p.strip() for p in re.split(r"[,、]", val) if p.strip()]
            elif key in ("system", "システム"):
                meta["systems"] += [p.strip() for p in re.split(r"[,、]", val) if p.strip()]
            elif key in ("supersedes", "置換"):
                meta["supersedes"] += structure.ID.findall(val)
            continue
        if m := _DECISION_LINE_RE.fullmatch(line):
            explicit_decisions.append(m.group(2).strip())
        elif m := _WITHDRAW_LINE_RE.fullmatch(line):
            explicit_withdrawals.append(m.group(2).strip())
        elif m := _CHANGE_LINE_RE.fullmatch(line):
            explicit_changes.append(m.group(2).strip())
        elif m := _PROPOSAL_LINE_RE.fullmatch(line):
            explicit_proposals.append(m.group(2).strip())
        elif m := _SUPPLEMENT_LINE_RE.fullmatch(line):
            explicit_supplements.append(m.group(2).strip())

    # Structured `- key: value` facts (excluding metadata keys).
    meta_keys = {
        "topic",
        "subject",
        "component",
        "environment",
        "env",
        "resource",
        "target",
        "system",
        "supersedes",
    }
    facts = {}
    for k, v in structure.bullet_facts(safe_text):
        if k not in meta_keys:
            facts.setdefault(k, []).append(v)

    # Also detect ADR/DEC references in the safe text (and PR title for github_pr).
    refs = [r for r in structure.ID.findall(safe_text) if not r.startswith("REQ-")]
    if not refs and document["kind"] == "github_pr":
        refs = [r for r in structure.ID.findall(document["title"]) if not r.startswith("REQ-")]
    refs = sorted(set(refs) | {r for r in meta["supersedes"] if not r.startswith("REQ-")})

    has_signal = bool(
        explicit_decisions
        or explicit_proposals
        or explicit_withdrawals
        or explicit_changes
        or explicit_supplements
        or facts
        or meta["topic"]
        or (
            refs
            and (
                _WITHDRAW_WORD_RE.search(safe_text)
                or _CHANGE_WORD_RE.search(safe_text)
                or _SUPPLEMENT_WORD_RE.search(safe_text)
                or _PROPOSAL_WORD_RE.search(safe_text)
                or _APPROVAL_CLAIM_RE.search(safe_text)
            )
        )
    )
    if not has_signal:
        return None

    # Scope extraction (explicit metadata > file path / text hints > PR title).
    scope_blob = "\n".join(part for part in (safe_text, document["title"], file_path or "") if part)
    environments = _normalize_envs(meta["environments"]) or _extract_envs_from_text(scope_blob)
    resources = sorted(set(meta["resources"]) | set(_extract_resources(scope_blob)))
    components = sorted(
        set(meta["components"]) | set(_extract_components(scope_blob, file_path, known_components))
    )
    systems = sorted(set(meta["systems"]))

    # Determine primary quote & statement text.
    primary = (
        (explicit_withdrawals[0] if explicit_withdrawals else None)
        or (explicit_changes[0] if explicit_changes else None)
        or (explicit_decisions[0] if explicit_decisions else None)
        or (explicit_proposals[0] if explicit_proposals else None)
        or (explicit_supplements[0] if explicit_supplements else None)
        or next(
            (
                line.strip()
                for line in lines
                if line.strip() and not _META_LINE_RE.fullmatch(line.strip())
            ),
            safe_text.strip(),
        )
    )

    # Classify mention intent.
    claims_approval = bool(_APPROVAL_CLAIM_RE.search(safe_text))
    if explicit_withdrawals or _WITHDRAW_WORD_RE.search(safe_text):
        intent = "withdrawal_proposal"
    elif explicit_changes or meta["supersedes"] or (refs and _CHANGE_WORD_RE.search(safe_text)):
        intent = "change_proposal"
    elif explicit_proposals or (not explicit_decisions and _PROPOSAL_WORD_RE.search(safe_text)):
        intent = "proposal_only"
    elif explicit_supplements or (refs and _SUPPLEMENT_WORD_RE.search(safe_text) and not facts):
        intent = "supplement"
    elif explicit_decisions or facts or meta["topic"] or claims_approval:
        intent = "decision_claim"
    else:
        intent = "proposal_only"

    title_source = meta["topic"] or primary
    topic_key = _canonical_topic_key(meta["topic"], list(facts.keys()), title_source)
    return {
        "source_kind": document["kind"],
        "title": _clean_text(title_source, 200),
        "summary": _clean_text(primary, 400),
        "topic_key": topic_key,
        "explicit_topic": meta["topic"],
        "refs": refs,
        "facts": facts,
        "intent": intent,
        "claims_approval": claims_approval,
        "scope": {
            "systems": systems,
            "components": components,
            "environments": environments,
            "resources": resources,
        },
        "evidence": _make_evidence(document, section, primary),
        "pr_number": _pr_number(document),
        "author": author,
        "author_association": assoc,
        "review_state": review_state,
        "raw_text": safe_text,
    }


# Scope compatibility & risk classification ------------------------------------------------


def _scope_compatible(a, b):
    """Strict non-empty intersection check: distinct environments/components/resources never merge."""
    for field in ("environments", "components", "resources"):
        sa, sb = set(a.get(field, [])), set(b.get(field, []))
        if sa and sb and not (sa & sb):
            return False
    return True


def _risk_assessment(
    scope,
    topic_key,
    text,
    structured_facts,
    relation_kind,
    policy,
    *,
    ambiguous=False,
    unverified_override=False,
    has_issues=False,
):
    reasons = []
    domains = set(policy["high_risk_domains"])
    if "production" in domains and "production" in set(scope.get("environments", [])):
        reasons.append("high_risk_domain:production")

    haystack = unicodedata.normalize(
        "NFKC",
        " ".join(
            [
                topic_key,
                text,
                " ".join(structured_facts.keys()),
                " ".join(scope.get("resources", [])),
                " ".join(scope.get("components", [])),
            ]
        ),
    ).casefold()
    for domain, keywords in HIGH_RISK_KEYWORDS.items():
        if domain not in domains:
            continue
        for kw in keywords:
            if kw.isascii():
                if re.search(rf"(?<![a-z0-9_]){re.escape(kw)}(?![a-z0-9_])", haystack):
                    reasons.append(f"high_risk_domain:{domain}")
                    break
            elif kw in haystack:
                reasons.append(f"high_risk_domain:{domain}")
                break

    if relation_kind == "conflict":
        reasons.append("conflict")
    if relation_kind == "withdrawal_proposal":
        reasons.append("withdrawal_proposal")
    if ambiguous:
        reasons.append("ambiguous_match")
    if unverified_override:
        reasons.append("unverified_authority")
    if has_issues:
        reasons.append("registry_approval_incomplete")

    high_triggers = {
        "conflict",
        "withdrawal_proposal",
        "ambiguous_match",
        "unverified_authority",
        "registry_approval_incomplete",
    }
    if any(r.startswith("high_risk_domain:") or r in high_triggers for r in reasons):
        return "high", sorted(set(reasons))
    if relation_kind == "change_proposal":
        reasons.append("change_proposal")
        return "medium", sorted(set(reasons))
    return "low", sorted(set(reasons))


# Core reconciliation ----------------------------------------------------------------------


def _decision_facts(decisions_list, documents):
    """{decision_id: {key: value}} from ADR documents."""
    by_doc = {d["id"]: d for d in documents}
    out = {}
    for item in decisions_list:
        facts = {}
        if item["basis"] == "explicit" and item["evidence"]:
            doc_id = item["evidence"][0]["ref"].split("#")[0]
            doc = by_doc.get(doc_id)
            if doc is not None:
                for sec in doc["sections"]:
                    for k, v in structure.bullet_facts(sec["text"]):
                        facts.setdefault(k, v)
                for k, v in doc.get("front_matter", {}).items():
                    if k not in structure.RESERVED_FRONT_MATTER and isinstance(v, str) and v:
                        facts.setdefault(k, v)
        out[item["id"]] = facts
    return out


def _decision_evidence(item, documents):
    by_doc = {d["id"]: d for d in documents}
    sections = {f"{d['id']}#{s['id']}": (d, s) for d in documents for s in d["sections"]}
    out = []
    for entry in item["evidence"]:
        ref = entry["ref"]
        pair = sections.get(ref)
        if pair is None:
            doc_id = ref.split("#")[0]
            doc = by_doc.get(doc_id)
            if doc and doc["sections"]:
                pair = (doc, doc["sections"][0])
        if pair is not None:
            doc, sec = pair
            out.append(_make_evidence(doc, sec, entry["quote"]))
    return out


def _decision_version_hash(linked_items):
    payload = [
        {
            "id": d["id"],
            "external_id": d.get("external_id"),
            "status": d["status"],
            "content": d["content"],
            "approvers": d["approvers"],
            "supersedes": d["supersedes"],
            "superseded_by": d["superseded_by"],
            "evidence": d["evidence"],
        }
        for d in sorted(linked_items, key=lambda x: x["id"])
    ]
    return records.fingerprint(payload)


def _hashes_for(candidate_id, evidence, scope, policy_hash, related_decision_version):
    ev_hash = records.fingerprint(
        sorted(
            (
                {
                    "source_id": e["source_id"],
                    "locator": e["locator"],
                    "content_sha256": e["content_sha256"],
                    "quote": e["quote"],
                    "author": e["author"],
                    "author_association": e["author_association"],
                    "review_state": e["review_state"],
                }
                for e in evidence
            ),
            key=lambda x: (x["source_id"], x["locator"], x["content_sha256"]),
        )
    )
    sc_hash = records.fingerprint(scope)
    fp = records.fingerprint(
        {
            "candidate_id": candidate_id,
            "evidence_hash": ev_hash,
            "scope_hash": sc_hash,
            "policy_hash": policy_hash,
            "related_decision_version": related_decision_version,
        }
    )
    return {
        "evidence_hash": ev_hash,
        "scope_hash": sc_hash,
        "policy_hash": policy_hash,
        "related_decision_version": related_decision_version,
        "confirmation_fingerprint": fp,
    }


def _dedupe_evidence(items):
    seen, out = set(), []
    for item in items:
        key = (item["source_id"], item["locator"], item["content_sha256"], item["quote"])
        if key not in seen:
            seen.add(key)
            out.append(item)
    return sorted(
        out, key=lambda e: (e["source_id"], e["locator"], e["document_id"], e["section_id"])
    )


def _question_for(candidate):
    scope_envs = ",".join(candidate["scope"]["environments"]) or "project"
    title = _clean_text(candidate["title"], 220)
    if candidate["relation_kind"] == "conflict":
        return f"[{candidate['id']}] Resolve conflict ({scope_envs}): {title}"[:500]
    if candidate["relation_kind"] == "withdrawal_proposal":
        return f"[{candidate['id']}] Confirm withdrawal ({scope_envs}): {title}"[:500]
    if candidate["ambiguous_match"]:
        return f"[{candidate['id']}] Clarify ambiguous decision match ({scope_envs}): {title}"[:500]
    return (
        f"[{candidate['id']}] Confirm high-risk or policy-gated decision ({scope_envs}): {title}"[
            :500
        ]
    )


def _options_for(candidate):
    if candidate["relation_kind"] == "withdrawal_proposal":
        return ["Keep existing decision", "Approve withdrawal via ADR", "Defer"]
    if candidate["relation_kind"] == "conflict":
        return ["Keep existing decision", "Accept new proposal via ADR", "Defer for discussion"]
    return ["Record as explicit ADR", "Reject proposal", "Defer"]


def reconcile(
    run_dir,
    root,
    project_id,
    *,
    principal_name=None,
    previous_run_id=None,
    policy_file=None,
    enqueue_decisions=False,
    task_context=None,
    now=None,
):
    """Run deterministic decision reconciliation for `run_dir` and `project_id`.
    Returns (report_dict, markdown_text, exit_code)."""
    project_id = _project_name(project_id)
    now = now or records.iso()

    # Access & knowledge index check (fail closed when principal is specified).
    if enqueue_decisions and task_context is None:
        raise InputError("--enqueue-decisions requires --task-file.")
    if task_context is not None and principal_name is None:
        principal_name = task_context["principal"]
    cfg_hash, kn_gen, known_components, kn_by_external, readable_kn = _check_access_and_knowledge(
        root, project_id, principal_name
    )
    policy = _load_policy(policy_file, cfg_hash)

    # Read run artifacts.
    doc_path = paths.child(run_dir, "documents.jsonl")
    dec_path = paths.child(run_dir, "decisions.json")
    if not doc_path.is_file() or not dec_path.is_file():
        raise InputError(
            "the run needs documents.jsonl and decisions.json: run `spec ingest` and `spec extract` first."
        )
    documents = records.read_jsonl(doc_path)
    documents_sha = records.sha256(doc_path.read_bytes())
    decisions_file = records.read_json(dec_path)
    records.validate("decision", decisions_file, "registry")
    problems = spec_registry.check(decisions_file["decisions"])
    if problems:
        raise InputError("Decision Registry breaks its invariants: " + "; ".join(problems[:5]))

    ingest_path = paths.child(run_dir, "ingest.json")
    ingest_data = records.read_json(ingest_path) if ingest_path.is_file() else None
    ingest_status = ingest_data["status"] if ingest_data else "absent"
    input_missing = list(ingest_data.get("input_missing", [])) if ingest_data else []

    findings_path = paths.child(run_dir, "findings.json")
    findings_data = records.read_json(findings_path) if findings_path.is_file() else None
    if findings_data is not None:
        records.validate("impact-report", findings_data, "findings_file")
    findings_status = findings_data["status"] if findings_data else "absent"

    previous = _load_previous(root, project_id, previous_run_id)
    confirmations = load_confirmations(root, project_id)

    # Collect PR head SHAs and stale / missing PRs.
    pr_heads = {}
    stale_prs = set()
    missing_prs = set()
    for doc in documents:
        pr = _pr_number(doc)
        if pr is not None and doc["kind"] == "github_pr":
            pr_heads[str(pr)] = doc["provenance"].get("sha")
    if findings_data is not None:
        for pr_row in findings_data["prs"]:
            num = pr_row["number"]
            pr_heads[str(num)] = pr_row.get("analyzed_head_sha") or pr_row.get("head_sha")
            if pr_row.get("stale"):
                stale_prs.add(num)
            if pr_row.get("missing"):
                missing_prs.add(num)
    failed_sources = {entry["source_id"] for entry in input_missing}
    for src in failed_sources:
        m = _PR_SOURCE_RE.fullmatch(src)
        if m:
            missing_prs.add(int(m.group(2)))

    # Index explicit and inferred decisions from decisions.json.
    dec_facts = _decision_facts(decisions_file["decisions"], documents)
    explicit_decisions = [d for d in decisions_file["decisions"] if d["basis"] == "explicit"]
    inferred_decisions = [d for d in decisions_file["decisions"] if d["basis"] == "inferred"]
    by_dec_id = {d["id"]: d for d in decisions_file["decisions"]}
    by_ext_id = {d["external_id"]: d for d in explicit_decisions if d.get("external_id")}

    # Precompute each explicit decision's canonical scope & topic key.
    dec_meta = {}
    for d in explicit_decisions:
        ev = _decision_evidence(d, documents)
        raw_blob = " ".join([d["title"], d["content"], " ".join(dec_facts[d["id"]].keys())])
        envs = _normalize_envs(d["scope"]["environments"]) or _extract_envs_from_text(raw_blob)
        comps = sorted(
            set(d["scope"]["components"])
            | set(_extract_components(raw_blob, None, known_components))
        )
        res = _extract_resources(raw_blob)
        scope = {
            "project_id": project_id,
            "systems": sorted(set(d["scope"]["systems"])),
            "components": comps,
            "environments": envs,
            "resources": res,
        }
        tkey = _canonical_topic_key(None, list(dec_facts[d["id"]].keys()), d["title"])
        cid = (
            candidate_id_external(project_id, d["external_id"])
            if d.get("external_id")
            else candidate_id_topic(project_id, scope, tkey)
        )
        dec_meta[d["id"]] = {
            "decision": d,
            "candidate_id": cid,
            "topic_key": tkey,
            "scope": scope,
            "facts": dec_facts[d["id"]],
            "evidence": ev,
        }

    # Build topic buckets keyed by stable candidate_id.
    buckets = {}

    def _ensure_bucket(cid, *, topic_key, title, summary, scope):
        if cid not in buckets:
            buckets[cid] = {
                "id": cid,
                "topic_key": topic_key,
                "title": title,
                "summary": summary,
                "scope": {
                    "project_id": project_id,
                    "systems": list(scope.get("systems", [])),
                    "components": list(scope.get("components", [])),
                    "environments": list(scope.get("environments", [])),
                    "resources": list(scope.get("resources", [])),
                },
                "explicit_decisions": [],
                "mentions": [],
                "findings": [],
                "ambiguous_candidates": set(),
            }
        return buckets[cid]

    # Seed buckets with explicit decisions (approved, proposed, unresolved).
    for d in explicit_decisions:
        if d["status"] in ("superseded", "rejected"):
            continue
        meta = dec_meta[d["id"]]
        b = _ensure_bucket(
            meta["candidate_id"],
            topic_key=meta["topic_key"],
            title=_clean_text(d["title"], 200),
            summary=_clean_text(d["content"] or d["title"], 400),
            scope=meta["scope"],
        )
        b["explicit_decisions"].append(d)

    # Extract deterministic mentions from non-ADR documents first, tracking covered sections.
    mentions = []
    covered_sections = set()
    for doc in documents:
        if doc["kind"] == "adr":
            continue
        for sec in doc["sections"]:
            mention = _extract_section_mention(doc, sec, known_components)
            if mention is not None:
                mentions.append(mention)
                covered_sections.add((doc["id"], sec["id"]))

    # Convert inferred decisions (`DCI-...`) into mentions only when their source section was
    # not already extracted with richer structured metadata.
    for d in inferred_decisions:
        ev = _decision_evidence(d, documents)
        if ev and all((item["document_id"], item["section_id"]) in covered_sections for item in ev):
            continue
        raw_blob = f"{d['title']} {d['content']}"
        facts = {}
        for k, v in structure.bullet_facts(d["content"]):
            facts.setdefault(k, []).append(v)
        scope = {
            "systems": sorted(set(d["scope"]["systems"])),
            "components": sorted(
                set(d["scope"]["components"])
                | set(_extract_components(raw_blob, None, known_components))
            ),
            "environments": _normalize_envs(d["scope"]["environments"])
            or _extract_envs_from_text(raw_blob),
            "resources": _extract_resources(raw_blob),
        }
        tkey = _canonical_topic_key(None, list(facts.keys()), d["title"])
        refs = [by_dec_id[s].get("external_id") or s for s in d["supersedes"] if s in by_dec_id]
        mentions.append(
            {
                "source_kind": "inferred_decision",
                "title": _clean_text(d["title"], 200),
                "summary": _clean_text(d["content"] or d["title"], 400),
                "topic_key": tkey,
                "explicit_topic": None,
                "refs": refs,
                "facts": facts,
                "intent": "change_proposal" if refs else "decision_claim",
                "claims_approval": False,
                "scope": scope,
                "evidence": ev[0]
                if ev
                else {
                    "source_id": f"run:{run_dir.name}/decisions.json",
                    "document_id": d["id"],
                    "section_id": "S1",
                    "locator": f"decisions.json#{d['id']}",
                    "url": None,
                    "quote": _clean_text(d["content"] or d["title"], 500),
                    "content_sha256": records.sha256(d["content"] or d["title"]),
                    "author": None,
                    "author_association": None,
                    "review_state": None,
                    "pr_number": None,
                },
                "pr_number": None,
                "author": None,
                "author_association": None,
                "review_state": None,
                "raw_text": raw_blob,
            }
        )

    # Reconcile each mention onto an existing explicit decision OR a stable topic bucket.
    active_explicit_ids = [d["id"] for d in explicit_decisions if d["status"] == "approved"]
    for m in mentions:
        matched_dec = None
        ambiguous = []

        # Priority 1: explicit external_id / DEC- id reference.
        ref_matches = []
        for ref in m["refs"]:
            target = by_ext_id.get(ref) or by_dec_id.get(ref)
            if target is not None and target["basis"] == "explicit":
                ref_matches.append(target)
        if len(ref_matches) == 1:
            matched_dec = ref_matches[0]
        elif len(ref_matches) > 1:
            active_refs = [d for d in ref_matches if d["status"] == "approved"]
            if len(active_refs) == 1:
                matched_dec = active_refs[0]
            else:
                ambiguous = sorted({d.get("external_id") or d["id"] for d in ref_matches})

        # Priority 2: structured scope + fact key / exact canonical topic key match (NO fuzzy text merge).
        if matched_dec is None and not ambiguous:
            fact_keys = set(m["facts"].keys())
            candidates_dec = []
            for did in active_explicit_ids:
                dmeta = dec_meta[did]
                if not _scope_compatible(m["scope"], dmeta["scope"]):
                    continue
                if (fact_keys and (fact_keys & set(dmeta["facts"].keys()))) or (
                    m["topic_key"] == dmeta["topic_key"]
                ):
                    candidates_dec.append(dmeta["decision"])
            if len(candidates_dec) == 1:
                matched_dec = candidates_dec[0]
            elif len(candidates_dec) > 1:
                ambiguous = sorted({d.get("external_id") or d["id"] for d in candidates_dec})

        if matched_dec is not None and not ambiguous:
            dmeta = dec_meta[matched_dec["id"]]
            cid = dmeta["candidate_id"]
            b = _ensure_bucket(
                cid,
                topic_key=dmeta["topic_key"],
                title=_clean_text(matched_dec["title"], 200),
                summary=_clean_text(matched_dec["content"] or matched_dec["title"], 400),
                scope=dmeta["scope"],
            )
            if matched_dec not in b["explicit_decisions"]:
                b["explicit_decisions"].append(matched_dec)
            b["mentions"].append(m)
        else:
            tkey = m["topic_key"]
            if ambiguous:
                tkey = "ambiguous:" + "+".join(ambiguous) + ":" + tkey
            cid = candidate_id_topic(project_id, m["scope"], tkey)
            b = _ensure_bucket(
                cid,
                topic_key=tkey,
                title=m["title"],
                summary=m["summary"],
                scope=m["scope"],
            )
            b["mentions"].append(m)
            b["ambiguous_candidates"].update(ambiguous)

    # Attach findings from `spec analyze` (`findings.json`) when available.
    if findings_data is not None:
        for finding in findings_data["findings"]:
            kind = finding["kind"]
            if kind not in ("semantic_conflict", "contradiction", "superseded_dependency"):
                continue
            attached = False
            for ent in finding["entities"]:
                target = by_dec_id.get(ent) or by_ext_id.get(ent)
                if target is not None and target["id"] in dec_meta:
                    dmeta = dec_meta[target["id"]]
                    b = _ensure_bucket(
                        dmeta["candidate_id"],
                        topic_key=dmeta["topic_key"],
                        title=_clean_text(target["title"], 200),
                        summary=_clean_text(target["content"] or target["title"], 400),
                        scope=dmeta["scope"],
                    )
                    if target not in b["explicit_decisions"]:
                        b["explicit_decisions"].append(target)
                    b["findings"].append(finding)
                    attached = True
            if (
                not attached
                and kind in ("semantic_conflict", "contradiction")
                and finding.get("key")
            ):
                key = finding["key"]
                fscope = {"systems": [], "components": [], "environments": [], "resources": []}
                cid = candidate_id_topic(project_id, fscope, f"facts:{key}")
                b = _ensure_bucket(
                    cid,
                    topic_key=f"facts:{key}",
                    title=f"Structured key conflict: {key}",
                    summary=_clean_text(finding["explanation"], 400),
                    scope=fscope,
                )
                b["findings"].append(finding)

    # Evaluate each reconciled bucket.
    previous_by_id = {c["id"]: c for c in previous["candidates"]} if previous else {}
    policy_notes = []
    has_external_claim = False
    candidates_out = []
    conflicts_out = []
    active_agreements_out = []

    for cid in sorted(buckets):
        b = buckets[cid]
        linked_decs = b["explicit_decisions"]
        approved_decs = [d for d in linked_decs if d["status"] == "approved"]
        bucket_mentions = b["mentions"]
        bucket_findings = b["findings"]
        ambiguous_list = sorted(b["ambiguous_candidates"])
        is_ambiguous = bool(ambiguous_list)

        # Merge scope across linked decisions and mentions.
        scope = {
            "project_id": project_id,
            "systems": sorted(
                {s for s in b["scope"]["systems"]}
                | {s for m in bucket_mentions for s in m["scope"]["systems"]}
            ),
            "components": sorted(
                {s for s in b["scope"]["components"]}
                | {s for m in bucket_mentions for s in m["scope"]["components"]}
            ),
            "environments": sorted(
                {s for s in b["scope"]["environments"]}
                | {s for m in bucket_mentions for s in m["scope"]["environments"]}
            ),
            "resources": sorted(
                {s for s in b["scope"]["resources"]}
                | {s for m in bucket_mentions for s in m["scope"]["resources"]}
            ),
        }

        # Aggregate structured facts and detect value conflicts.
        structured_facts = {}
        reg_facts = {}
        for d in approved_decs:
            for k, v in dec_facts[d["id"]].items():
                reg_facts.setdefault(k, set()).add(v)
                structured_facts.setdefault(k, set()).add(v)
        mention_facts = {}
        for m in bucket_mentions:
            for k, vals in m["facts"].items():
                for v in vals:
                    mention_facts.setdefault(k, set()).add(v)
                    structured_facts.setdefault(k, set()).add(v)
        structured_facts_sorted = {k: sorted(v) for k, v in sorted(structured_facts.items())}

        value_conflict_keys = sorted(k for k, vals in mention_facts.items() if len(vals) > 1)
        registry_mismatch_keys = sorted(
            k for k, vals in mention_facts.items() if k in reg_facts and not (vals <= reg_facts[k])
        )
        has_finding_conflict = any(
            f["kind"] in ("semantic_conflict", "contradiction") for f in bucket_findings
        )
        has_withdrawal = any(m["intent"] == "withdrawal_proposal" for m in bucket_mentions)
        has_change = any(m["intent"] == "change_proposal" for m in bucket_mentions) or bool(
            registry_mismatch_keys
        )
        has_external_approval_claim = any(m["claims_approval"] for m in bucket_mentions)
        unverified_authority = any(
            (m["claims_approval"] or m["intent"] in ("change_proposal", "withdrawal_proposal"))
            and m["author_association"] not in _TRUSTED_ASSOCIATIONS
            for m in bucket_mentions
        )
        has_registry_issues = any(
            bool(d["issues"]) or d["status"] == "unresolved" for d in linked_decs
        )
        has_superseded_ref = any(d["status"] == "superseded" for d in linked_decs) and bool(
            bucket_mentions or bucket_findings
        )

        # Determine relation_kind.
        if (
            has_finding_conflict
            or value_conflict_keys
            or (len(reg_facts) and any(len(v) > 1 for v in reg_facts.values()))
        ):
            relation_kind = "conflict"
        elif has_withdrawal:
            relation_kind = "withdrawal_proposal"
        elif approved_decs and has_change:
            relation_kind = "change_proposal"
        elif approved_decs and bucket_mentions:
            intents = {m["intent"] for m in bucket_mentions}
            if intents == {"proposal_only"}:
                relation_kind = "proposal_only"
            else:
                relation_kind = "supplement"
        elif approved_decs:
            relation_kind = "supplement"
        elif has_superseded_ref:
            relation_kind = "change_proposal" if has_change else "supplement"
        elif bucket_mentions and all(m["intent"] == "proposal_only" for m in bucket_mentions):
            relation_kind = "proposal_only"
        elif has_change:
            relation_kind = "change_proposal"
        else:
            relation_kind = "new"

        # Aggregate evidence and related PRs.
        evidence = []
        for d in linked_decs:
            evidence += _decision_evidence(d, documents)
        for m in bucket_mentions:
            evidence.append(m["evidence"])
        evidence = _dedupe_evidence(evidence)

        related_prs = sorted(
            {m["pr_number"] for m in bucket_mentions if m["pr_number"] is not None}
            | {pr for f in bucket_findings for pr in f["prs"]}
            | {e["pr_number"] for e in evidence if e["pr_number"] is not None}
        )
        head_shas = {str(pr): pr_heads.get(str(pr)) for pr in related_prs if str(pr) in pr_heads}

        # Check linked decisions & knowledge record IDs (including access-loss detection).
        linked_entries = []
        access_lost = False
        prev_cand = previous_by_id.get(cid)
        prev_kn_ids = {
            ld["knowledge_record_id"]
            for ld in (prev_cand["linked_decisions"] if prev_cand else [])
            if ld.get("knowledge_record_id")
        }
        for d in linked_decs:
            ext = d.get("external_id")
            kn_id = kn_by_external.get(ext) if ext else None
            rel = (
                "exact"
                if d["status"] == "approved" and relation_kind == "supplement"
                else (
                    relation_kind
                    if relation_kind
                    in ("supplement", "change_proposal", "conflict", "withdrawal_proposal")
                    else "exact"
                )
            )
            linked_entries.append(
                {
                    "decision_id": d["id"],
                    "external_id": ext,
                    "status": d["status"],
                    "relation": rel,
                    "knowledge_record_id": kn_id,
                }
            )
        if principal_name is not None and prev_kn_ids and not (prev_kn_ids <= readable_kn):
            access_lost = True

        # Determine freshness (stale/partial/access_lost).
        bucket_sources = {e["source_id"] for e in evidence}
        if access_lost:
            freshness = "access_lost"
        elif any(pr in stale_prs for pr in related_prs):
            freshness = "stale"
        elif (bucket_sources & failed_sources) or any(pr in missing_prs for pr in related_prs):
            freshness = "partial"
        else:
            freshness = "fresh"

        # Determine approval_basis (preserving existing approval boundaries!).
        if (
            approved_decs
            and relation_kind == "supplement"
            and not has_change
            and not has_withdrawal
            and not is_ambiguous
        ):
            approvers = sorted(
                {f"{a['name']} ({a['role']})" for d in approved_decs for a in d["approvers"]}
            )
            approval_basis = {
                "status": "verified_explicit_registry",
                "approvers": approvers,
                "policy_gate_reason": None,
            }
        elif has_external_approval_claim:
            has_external_claim = True
            claimants = sorted(
                {m["author"] for m in bucket_mentions if m["claims_approval"] and m["author"]}
            )
            approval_basis = {
                "status": "unverified_external",
                "approvers": claimants,
                "policy_gate_reason": "external_approval_reuse_disabled_by_policy",
            }
        else:
            approval_basis = {
                "status": "none",
                "approvers": [],
                "policy_gate_reason": None,
            }

        # Risk & 3-tier triage.
        risk_text = " ".join([b["title"], b["summary"], *(m["raw_text"] for m in bucket_mentions)])
        risk, risk_reasons = _risk_assessment(
            scope,
            b["topic_key"],
            risk_text,
            structured_facts_sorted,
            relation_kind,
            policy,
            ambiguous=is_ambiguous,
            unverified_override=bool(
                unverified_authority and (approved_decs or has_external_approval_claim)
            ),
            has_issues=has_registry_issues,
        )
        if has_superseded_ref:
            risk = "high"
            risk_reasons = sorted(set(risk_reasons) | {"superseded_decision_reference"})

        # Triage classification:
        # 1) explicit_agreement: ONLY verified explicit approved registry decision with no
        #    pending proposals/changes/withdrawals/conflicts/staleness.
        if (
            approval_basis["status"] == "verified_explicit_registry"
            and freshness == "fresh"
            and not has_registry_issues
        ):
            triage = "explicit_agreement"
        # 2) requires_individual_decision: conflict, withdrawal, change to active decision, high-risk,
        #    ambiguous match, unverified authority override, access_lost, or registry approval_incomplete.
        elif (
            relation_kind in ("conflict", "withdrawal_proposal")
            or (approved_decs and has_change)
            or risk == "high"
            or is_ambiguous
            or has_registry_issues
            or freshness == "access_lost"
            or (unverified_authority and has_external_approval_claim)
        ):
            triage = "requires_individual_decision"
        # 3) inferred_agreement: low/medium risk unconfirmed candidate (batch review eligible when fresh).
        else:
            triage = "inferred_agreement"

        # Hashes & incremental confirmation / reconfirmation check.
        rel_ver = _decision_version_hash(linked_decs)
        hashes = _hashes_for(cid, evidence, scope, policy["policy_hash"], rel_ver)

        reconfirmation_reasons = []
        reused_from_previous = False
        conf_entry = confirmations["entries"].get(cid)

        if triage == "explicit_agreement":
            confirmation_status = "reused_explicit"
            if (
                prev_cand
                and prev_cand["hashes"]["confirmation_fingerprint"]
                == hashes["confirmation_fingerprint"]
            ):
                reused_from_previous = True
        else:
            if conf_entry is not None:
                if conf_entry["evidence_hash"] != hashes["evidence_hash"]:
                    reconfirmation_reasons.append("evidence_changed")
                if conf_entry["scope_hash"] != hashes["scope_hash"]:
                    reconfirmation_reasons.append("scope_changed")
                if conf_entry["policy_hash"] != hashes["policy_hash"]:
                    reconfirmation_reasons.append("policy_changed")
                if conf_entry["related_decision_version"] != hashes["related_decision_version"]:
                    reconfirmation_reasons.append("related_decision_changed")
                if relation_kind == "conflict":
                    reconfirmation_reasons.append("new_conflicting_evidence")
                if freshness == "access_lost":
                    reconfirmation_reasons.append("access_lost")
                elif freshness == "partial":
                    reconfirmation_reasons.append("fetch_failed")
                elif freshness == "stale":
                    reconfirmation_reasons.append("head_sha_changed")
                if (
                    prev_cand
                    and prev_cand.get("head_shas") != head_shas
                    and "head_sha_changed" not in reconfirmation_reasons
                ):
                    if any(
                        prev_cand["head_shas"].get(k) != v
                        for k, v in head_shas.items()
                        if k in prev_cand["head_shas"]
                    ):
                        reconfirmation_reasons.append("head_sha_changed")

                if not reconfirmation_reasons and triage == "inferred_agreement":
                    action_map = {
                        "confirm": "confirmed_candidate",
                        "defer": "deferred",
                        "exclude": "excluded",
                        "reject": "rejected",
                    }
                    confirmation_status = action_map[conf_entry["action"]]
                    reused_from_previous = True
                else:
                    confirmation_status = (
                        "escalated"
                        if triage == "requires_individual_decision"
                        else "needs_reconfirmation"
                    )
            else:
                if (
                    prev_cand
                    and prev_cand["hashes"]["confirmation_fingerprint"]
                    == hashes["confirmation_fingerprint"]
                    and freshness == "fresh"
                ):
                    reused_from_previous = True
                if freshness == "access_lost":
                    reconfirmation_reasons.append("access_lost")
                elif freshness == "partial":
                    reconfirmation_reasons.append("fetch_failed")
                elif freshness == "stale":
                    reconfirmation_reasons.append("head_sha_changed")
                confirmation_status = (
                    "escalated" if triage == "requires_individual_decision" else "unconfirmed"
                )

        batch_eligible = (
            triage == "inferred_agreement"
            and risk != "high"
            and relation_kind not in ("conflict", "withdrawal_proposal")
            and freshness == "fresh"
            and not is_ambiguous
            and confirmation_status in ("unconfirmed", "needs_reconfirmation")
        )

        candidate = {
            "id": cid,
            "topic_key": b["topic_key"][:240],
            "title": b["title"][:300],
            "summary": b["summary"][:500],
            "structured_facts": structured_facts_sorted,
            "relation_kind": relation_kind,
            "triage": triage,
            "confirmation_status": confirmation_status,
            "batch_eligible": batch_eligible,
            "risk": risk,
            "risk_reasons": risk_reasons,
            "scope": scope,
            "linked_decisions": linked_entries,
            "related_prs": related_prs,
            "head_shas": head_shas,
            "evidence": evidence,
            "approval_basis": approval_basis,
            "freshness": freshness,
            "ambiguous_match": is_ambiguous,
            "ambiguous_candidates": ambiguous_list,
            "reused_from_previous": reused_from_previous,
            "reconfirmation_reasons": sorted(set(reconfirmation_reasons)),
            "hashes": hashes,
            "decision_request_id": None,
        }
        candidates_out.append(candidate)

        # Record conflicts cleanly.
        if relation_kind == "conflict":
            ckind = (
                "semantic_conflict"
                if any(f["kind"] == "semantic_conflict" for f in bucket_findings)
                else (
                    "registry_contradiction"
                    if registry_mismatch_keys
                    or any(f["kind"] == "contradiction" for f in bucket_findings)
                    else "value_conflict"
                )
            )
            detail_parts = []
            if value_conflict_keys:
                detail_parts.append(
                    "conflicting values for "
                    + ", ".join(f"{k}={structured_facts_sorted[k]}" for k in value_conflict_keys)
                )
            if registry_mismatch_keys:
                detail_parts.append(
                    "differs from registry for " + ", ".join(registry_mismatch_keys)
                )
            if bucket_findings:
                detail_parts.append(bucket_findings[0]["explanation"][:300])
            conflicts_out.append(
                {
                    "kind": ckind,
                    "candidate_ids": [cid],
                    "decision_ids": sorted({d["id"] for d in linked_decs}),
                    "prs": related_prs,
                    "detail": _clean_text(
                        "; ".join(detail_parts) or f"Conflict on {b['title']}", 1000
                    ),
                    "requires_individual_decision": True,
                }
            )
        elif relation_kind == "withdrawal_proposal" and approved_decs:
            conflicts_out.append(
                {
                    "kind": "withdrawal_conflict",
                    "candidate_ids": [cid],
                    "decision_ids": sorted({d["id"] for d in approved_decs}),
                    "prs": related_prs,
                    "detail": _clean_text(
                        f"Withdrawal proposed for active decision {approved_decs[0].get('external_id') or approved_decs[0]['id']}; active decision stays in force until approved.",
                        1000,
                    ),
                    "requires_individual_decision": True,
                }
            )
        elif is_ambiguous:
            conflicts_out.append(
                {
                    "kind": "ambiguous_match",
                    "candidate_ids": [cid],
                    "decision_ids": ambiguous_list,
                    "prs": related_prs,
                    "detail": _clean_text(
                        f"Ambiguous match across decisions {', '.join(ambiguous_list)}; kept unresolved.",
                        1000,
                    ),
                    "requires_individual_decision": True,
                }
            )

        # Build active_agreements entries (existing approved decisions NEVER auto-expired!).
        for d in approved_decs:
            ext = d.get("external_id")
            active_agreements_out.append(
                {
                    "candidate_id": cid,
                    "decision_id": d["id"],
                    "external_id": ext,
                    "knowledge_record_id": kn_by_external.get(ext) if ext else None,
                    "title": _clean_text(d["title"], 300),
                    "status": "approved",
                    "scope": dec_meta[d["id"]]["scope"],
                    "approvers": d["approvers"],
                    "decided_at": d["decided_at"],
                    "reused_without_reconfirmation": triage == "explicit_agreement",
                    "freshness": freshness,
                    "related_prs": related_prs,
                    "pending_changes": [cid]
                    if relation_kind in ("change_proposal", "withdrawal_proposal")
                    else [],
                    "conflicts": [cid] if relation_kind == "conflict" else [],
                    "evidence": _decision_evidence(d, documents),
                }
            )

    # Carry forward candidates whose sources failed to fetch (NEVER treat fetch failure as deleted or agreed!).
    current_ids = {c["id"] for c in candidates_out}
    carried_forward = []
    if previous is not None and (failed_sources or missing_prs or stale_prs):
        for prev_id, prev_cand in sorted(previous_by_id.items()):
            if prev_id in current_ids:
                continue
            prev_sources = {e["source_id"] for e in prev_cand["evidence"]}
            prev_prs = set(prev_cand["related_prs"])
            if (prev_sources & failed_sources) or (prev_prs & (missing_prs | stale_prs)):
                carried_status = "stale" if (prev_prs & stale_prs) else "partial"
                reason = "head_sha_changed" if carried_status == "stale" else "fetch_failed"
                carried = {
                    **prev_cand,
                    "freshness": carried_status,
                    "batch_eligible": False,
                    "reused_from_previous": False,
                    "confirmation_status": "needs_reconfirmation"
                    if prev_cand["triage"] != "requires_individual_decision"
                    else "escalated",
                    "reconfirmation_reasons": sorted(
                        set(prev_cand.get("reconfirmation_reasons", [])) | {reason}
                    ),
                }
                candidates_out.append(carried)
                carried_forward.append(prev_id)
                current_ids.add(prev_id)

    candidates_out.sort(key=lambda c: c["id"])
    active_agreements_out.sort(key=lambda a: (a["decision_id"], a["candidate_id"]))
    conflicts_numbered = [
        {"id": records.record_id("CF", idx), **entry}
        for idx, entry in enumerate(conflicts_out, start=1)
    ]

    # Build deduplicated escalation queue and optionally enqueue into knowledge/decisions/.
    escalation_queue = []
    for c in candidates_out:
        if c["triage"] != "requires_individual_decision":
            continue
        kn_ids = sorted(
            {
                ld["knowledge_record_id"]
                for ld in c["linked_decisions"]
                if ld.get("knowledge_record_id")
            }
        )
        question = _question_for(c)
        options = _options_for(c)
        enqueue_status = "not_requested"
        dr_id = None
        if enqueue_decisions:
            assert task_context is not None
            if kn_ids:
                head_sha = next(
                    (sha for sha in c["head_shas"].values() if sha), None
                ) or task_context.get("base_sha")
                res = knowledge_decisions.put(
                    root,
                    task_context,
                    question=question,
                    options=options,
                    evidence_ids=kn_ids,
                    risk=c["risk"],
                    now=now,
                    head_sha=head_sha,
                    topic_id=c["id"],
                )
                enqueue_status = res["status"]
                dr_id = res["request"]["id"]
                c["decision_request_id"] = dr_id
            else:
                enqueue_status = "no_indexed_evidence"
        escalation_queue.append(
            {
                "topic_id": c["id"],
                "question": question,
                "options": options,
                "risk": c["risk"],
                "relation_kind": c["relation_kind"],
                "evidence_ids": kn_ids,
                "related_prs": c["related_prs"],
                "decision_request_id": dr_id,
                "enqueue_status": enqueue_status,
            }
        )

    # Policy notes (explicitly surfacing boundaries that remain disabled).
    if has_external_claim:
        policy_notes.append(
            "External approval statements in PRs/reviews/comments/minutes were NOT auto-reused as approved "
            "(policy external_approval_reuse=disabled); they are held as candidates or escalated until a "
            "policy authorizing verified external approvers is approved."
        )
    policy_notes.append(
        "Batch confirmation (`spec reconcile-confirm`) records candidate review in reconciliation/confirmations.json "
        "only and NEVER promotes candidates to approved decisions or mandatory rules (policy batch_promotion=disabled)."
    )

    # Diff from previous run.
    prev_ids = set(previous_by_id)
    added = sorted(cid for cid in current_ids if cid not in prev_ids)
    removed = sorted(cid for cid in prev_ids if cid not in current_ids)
    updated, resolved, reopened, unchanged, reconf_avoided = [], [], [], [], []
    for c in candidates_out:
        cid = c["id"]
        if cid in carried_forward:
            continue
        if c["confirmation_status"] == "confirmed_candidate" and c["reused_from_previous"]:
            reconf_avoided.append(cid)
        if cid not in prev_ids:
            continue
        prev = previous_by_id[cid]
        if c["confirmation_status"] == "needs_reconfirmation" or (
            prev["confirmation_status"] in ("confirmed_candidate", "reused_explicit")
            and c["confirmation_status"] in ("unconfirmed", "needs_reconfirmation", "escalated")
        ):
            reopened.append(cid)
        elif prev["triage"] != "explicit_agreement" and c["triage"] == "explicit_agreement":
            resolved.append(cid)
        elif (
            prev["hashes"]["confirmation_fingerprint"] != c["hashes"]["confirmation_fingerprint"]
            or prev["triage"] != c["triage"]
            or prev["relation_kind"] != c["relation_kind"]
        ):
            updated.append(cid)
        else:
            unchanged.append(cid)

    # Overall status (aligning with complete / partial / stale).
    if (
        stale_prs
        or findings_status == "stale"
        or any(c["freshness"] == "stale" for c in candidates_out)
    ):
        overall_status = "stale"
    elif (
        ingest_status == "partial"
        or findings_status == "partial"
        or bool(input_missing)
        or bool(missing_prs)
        or any(c["freshness"] in ("partial", "access_lost") for c in candidates_out)
    ):
        overall_status = "partial"
    else:
        overall_status = "complete"

    report = {
        "schema_version": records.SCHEMA_VERSION,
        "run_id": run_dir.name,
        "created_at": now,
        "project_id": project_id,
        "previous_run_id": previous["run_id"] if previous else None,
        "status": overall_status,
        "policy": policy,
        "sources": {
            "documents_sha256": documents_sha,
            "ingest_status": ingest_status,
            "input_missing": input_missing,
            "findings_status": findings_status,
            "knowledge_generation": kn_gen,
            "pr_heads": pr_heads,
        },
        "active_agreements": active_agreements_out,
        "candidates": candidates_out,
        "conflicts": conflicts_numbered,
        "diff_from_previous": {
            "previous_run_id": previous["run_id"] if previous else None,
            "added": added,
            "updated": sorted(updated),
            "removed": removed,
            "resolved": sorted(resolved),
            "reopened": sorted(reopened),
            "unchanged": sorted(unchanged),
            "reconfirmation_avoided": sorted(reconf_avoided),
            "fetch_failed_carried_forward": sorted(carried_forward),
        },
        "escalation_queue": escalation_queue,
        "policy_notes": policy_notes,
        "metrics": {
            "active_agreements": len(active_agreements_out),
            "explicit_reused": sum(
                1 for c in candidates_out if c["triage"] == "explicit_agreement"
            ),
            "inferred_candidates": sum(
                1 for c in candidates_out if c["triage"] == "inferred_agreement"
            ),
            "batch_eligible": sum(1 for c in candidates_out if c["batch_eligible"]),
            "confirmed_candidates": sum(
                1 for c in candidates_out if c["confirmation_status"] == "confirmed_candidate"
            ),
            "individual_decisions": len(escalation_queue),
            "conflicts": len(conflicts_numbered),
            "unchanged_reused": sum(1 for c in candidates_out if c["reused_from_previous"]),
            "reconfirmation_needed": sum(
                1 for c in candidates_out if c["confirmation_status"] == "needs_reconfirmation"
            ),
            "fetch_failed_carried_forward": len(carried_forward),
            "llm_calls": 0,
            "llm_tokens": 0,
        },
    }
    records.validate("spec-reconciliation", report)
    md = render_markdown(report)
    records.write_json(paths.child(run_dir, "reconciliation.json"), report)
    paths.write_private(paths.child(run_dir, "reconciliation.md"), md)
    with _locked(root, project_id) as folder:
        _atomic_write_json(paths.child(folder, LATEST_FILE), report)

    blocking = overall_status != "complete" or any(
        item["risk"] == "high" or item["relation_kind"] == "conflict" for item in escalation_queue
    )
    return report, md, (EXIT_QUALITY if blocking else EXIT_OK)


# Markdown diff report ---------------------------------------------------------------------


def _scope_label(scope):
    parts = [f"project={scope['project_id']}"]
    if scope["components"]:
        parts.append("comp=" + ",".join(scope["components"]))
    if scope["environments"]:
        parts.append("env=" + ",".join(scope["environments"]))
    if scope["resources"]:
        parts.append("res=" + ",".join(scope["resources"]))
    return "; ".join(parts)


def _linked_label(linked):
    if not linked:
        return "-"
    return ", ".join(
        f"{item.get('external_id') or item['decision_id']}({item['status']}:{item['relation']})"
        for item in linked
    )


def render_markdown(report):
    cell, block = report_stage.cell, report_stage.block
    m = report["metrics"]
    lines = [
        f"# Decision Reconciliation Report ({cell(report['project_id'])} / {cell(report['run_id'])})",
        "",
        f"- 状態: {report['status']}",
        f"- 前回 run: {report['previous_run_id'] or 'なし'}",
        f"- policy_hash: `{report['policy']['policy_hash'][:16]}` "
        f"(external_approval_reuse={report['policy']['external_approval_reuse']}, "
        f"batch_promotion={report['policy']['batch_promotion']})",
        f"- 件数: active={m['active_agreements']}, explicit_reused={m['explicit_reused']}, "
        f"inferred={m['inferred_candidates']} (batch_eligible={m['batch_eligible']}), "
        f"individual={m['individual_decisions']}, conflicts={m['conflicts']}, "
        f"reconfirm_needed={m['reconfirmation_needed']}, llm_calls={m['llm_calls']}",
        "",
        "外部入力（PR 本文・レビュー・コメント・引用）はすべて DATA としてエスケープまたはコードブロック化しています。",
        "",
        "## 1. 現在有効な合意（Active Agreements）",
        "",
    ]
    if report["active_agreements"]:
        lines += [
            "| 論点ID | 決定ID | 内容 | 適用範囲 | 承認者 | 再利用 | 鮮度 | 関連PR | 保留中の変更/矛盾 |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for a in report["active_agreements"]:
            prs = ", ".join(f"#{n}" for n in a["related_prs"]) or "-"
            approvers = ", ".join(f"{p['name']}({p['role']})" for p in a["approvers"])
            pending = ", ".join(a["pending_changes"] + a["conflicts"]) or "-"
            lines.append(
                f"| {a['candidate_id']} | {cell(a['external_id'] or a['decision_id'])} | "
                f"{cell(a['title'])} | {cell(_scope_label(a['scope']))} | {cell(approvers)} | "
                f"{'yes' if a['reused_without_reconfirmation'] else 'no'} | {a['freshness']} | "
                f"{prs} | {cell(pending)} |"
            )
    else:
        lines.append("現在有効な合意はありません。")

    diff = report["diff_from_previous"]
    lines += [
        "",
        "## 2. 前回からの変更（Diff from Previous）",
        "",
        f"- added: {', '.join(diff['added']) or '-'}",
        f"- updated: {', '.join(diff['updated']) or '-'}",
        f"- removed: {', '.join(diff['removed']) or '-'}",
        f"- resolved: {', '.join(diff['resolved']) or '-'}",
        f"- reopened: {', '.join(diff['reopened']) or '-'}",
        f"- unchanged: {len(diff['unchanged'])} 件",
        f"- reconfirmation_avoided: {len(diff['reconfirmation_avoided'])} 件",
        f"- fetch_failed_carried_forward: {', '.join(diff['fetch_failed_carried_forward']) or '-'}",
        "",
        "## 3. 未確認候補（Batch Review Candidates）",
        "",
    ]
    unconfirmed = [c for c in report["candidates"] if c["triage"] == "inferred_agreement"]
    if unconfirmed:
        lines += [
            "| 論点ID | 内容 | 種別 | 状態 | 一括対象 | 適用範囲 | 承認根拠 | 関連PR | 旧決定との関係 | 確認ハッシュ |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        for c in unconfirmed:
            prs = ", ".join(f"#{n}" for n in c["related_prs"]) or "-"
            lines.append(
                f"| {c['id']} | {cell(c['title'])} | {c['relation_kind']} | "
                f"{c['confirmation_status']} | {'yes' if c['batch_eligible'] else 'no'} | "
                f"{cell(_scope_label(c['scope']))} | {cell(c['approval_basis']['status'])} | "
                f"{prs} | {cell(_linked_label(c['linked_decisions']))} | "
                f"`{c['hashes']['confirmation_fingerprint'][:12]}` |"
            )
    else:
        lines.append("未確認候補はありません。")

    lines += ["", "## 4. 矛盾（Conflicts）", ""]
    if report["conflicts"]:
        lines += ["| ID | 種別 | 論点ID | 決定ID | 関連PR | 詳細 |", "|---|---|---|---|---|---|"]
        for cf in report["conflicts"]:
            prs = ", ".join(f"#{n}" for n in cf["prs"]) or "-"
            lines.append(
                f"| {cf['id']} | {cf['kind']} | {', '.join(cf['candidate_ids'])} | "
                f"{', '.join(cf['decision_ids']) or '-'} | {prs} | {cell(cf['detail'])} |"
            )
    else:
        lines.append("矛盾はありません。")

    lines += ["", "## 5. 個別確認が必要な論点（Individual Decisions Needed）", ""]
    individual = [c for c in report["candidates"] if c["triage"] == "requires_individual_decision"]
    if individual:
        lines += [
            "| 論点ID | 内容 | 種別 | リスク | 理由 | 適用範囲 | 関連PR | 旧決定との関係 | Decision Request |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for c in individual:
            prs = ", ".join(f"#{n}" for n in c["related_prs"]) or "-"
            lines.append(
                f"| {c['id']} | {cell(c['title'])} | {c['relation_kind']} | {c['risk']} | "
                f"{cell(', '.join(c['risk_reasons']))} | {cell(_scope_label(c['scope']))} | "
                f"{prs} | {cell(_linked_label(c['linked_decisions']))} | "
                f"{c['decision_request_id'] or '-'} |"
            )
    else:
        lines.append("個別確認が必要な論点はありません。")

    lines += ["", "## 6. 根拠の詳細（Evidence）", ""]
    for c in report["candidates"]:
        lines.append(f"### {c['id']} {cell(c['title'])} ({c['triage']} / {c['relation_kind']})")
        lines.append("")
        for ev in c["evidence"][:5]:
            loc = ev["url"] or ev["locator"]
            lines.append(
                f"- source: {cell(ev['source_id'])} | ref: {cell(loc)} | author: {cell(ev['author'] or '-')}"
            )
            lines.append("")
            lines.append(block(ev["quote"]))

    lines += ["## 7. ポリシー境界メモ", ""]
    for note in report["policy_notes"]:
        lines.append(f"- {cell(note)}")
    lines.append("")
    return "\n".join(lines)


# Batch confirmation UX (TTY human gate, locked hashes, high-risk refused) -----------------


def batch_confirmation_digest(project_id, run_id, actions):
    """Hash covering the exact locked candidate fingerprints and per-item actions."""
    return records.fingerprint(
        {
            "project_id": project_id,
            "run_id": run_id,
            "items": sorted(
                (
                    {
                        "candidate_id": item["candidate_id"],
                        "action": item["action"],
                        "confirmation_fingerprint": item["confirmation_fingerprint"],
                        "evidence_hash": item["evidence_hash"],
                        "policy_hash": item["policy_hash"],
                    }
                    for item in actions
                ),
                key=lambda x: x["candidate_id"],
            ),
        }
    )


def _batch_screen(project_id, run_id, planned, digest):
    cell = report_stage.cell
    lines = [
        f"# Batch Candidate Review ({cell(project_id)} / {cell(run_id)})",
        "",
        f"- confirmation_sha256: `{digest}`",
        "- 注意: この操作はプロジェクト候補台帳（reconciliation/confirmations.json）のみを更新します。",
        "  承認済み台帳（decisions.json）・knowledge index・mandatory ルールへは昇格しません。",
        "",
        "| 論点ID | 操作 | 内容 | 適用範囲 | evidence_hash | confirmation_fingerprint |",
        "|---|---|---|---|---|---|",
    ]
    for item in planned:
        lines.append(
            f"| {item['candidate_id']} | {item['action']} | {cell(item['title'])} | "
            f"{cell(_scope_label(item['scope']))} | `{item['evidence_hash'][:12]}` | "
            f"`{item['confirmation_fingerprint'][:12]}` |"
        )
    return "\n".join(lines)


def _load_lock_map(lock_file):
    if lock_file is None:
        return None
    path = Path(lock_file)
    if path.is_symlink():
        raise BoundaryError(f"refused to read --lock-file through a symlink: {path}")
    if not path.is_file():
        raise InputError(f"--lock-file is not a file: {path}")
    data = records.read_json(path)
    if isinstance(data, dict) and "candidates" in data and isinstance(data["candidates"], list):
        return {
            c["id"]: c["hashes"]["confirmation_fingerprint"]
            for c in data["candidates"]
            if isinstance(c, dict) and "id" in c and "hashes" in c
        }
    if isinstance(data, dict) and all(
        isinstance(k, str) and isinstance(v, str) for k, v in data.items()
    ):
        return dict(data)
    raise InputError(
        "--lock-file must be a reconciliation.json or a {candidate_id: confirmation_fingerprint} JSON object."
    )


def confirm_batch(
    run_dir,
    root,
    project_id,
    *,
    responder,
    confirm_ids=(),
    defer_ids=(),
    exclude_ids=(),
    reject_ids=(),
    lock_file=None,
    ask,
    show,
    now=None,
    env=None,
):
    """Record human batch confirmation/deferral/exclusion/rejection for low/medium-risk candidates.
    Refuses high-risk/ineligible items (exit 3) and items changed since lock snapshot (exit 1)."""
    project_id = _project_name(project_id)
    responder = knowledge_decisions.require_person(responder, env)
    now = now or records.iso()

    action_pairs = (
        [(cid, "confirm") for cid in confirm_ids]
        + [(cid, "defer") for cid in defer_ids]
        + [(cid, "exclude") for cid in exclude_ids]
        + [(cid, "reject") for cid in reject_ids]
    )
    if not action_pairs:
        raise InputError("give at least one of --confirm, --defer, --exclude, or --reject.")
    seen = set()
    for cid, _ in action_pairs:
        if not CANDIDATE_ID_RE.fullmatch(cid):
            raise InputError(
                f"invalid candidate id {cid!r}: expected DCN- and 12 lower-case hex digits."
            )
        if cid in seen:
            raise InputError(f"candidate {cid} was listed more than once.")
        seen.add(cid)

    rec_path = paths.child(run_dir, "reconciliation.json")
    if not rec_path.is_file():
        raise InputError("the run has no reconciliation.json: run `spec reconcile` first.")
    current = records.read_json(rec_path)
    records.validate("spec-reconciliation", current)
    if current["project_id"] != project_id:
        raise InputError(
            f"reconciliation.json is for project {current['project_id']!r}, not {project_id!r}."
        )
    by_id = {c["id"]: c for c in current["candidates"]}
    lock_map = _load_lock_map(lock_file)

    planned = []
    for cid, action in sorted(action_pairs, key=lambda pair: pair[0]):
        cand = by_id.get(cid)
        if cand is None:
            raise InputError(f"candidate {cid} is not in {run_dir.name}/reconciliation.json.")
        if action == "confirm" and not cand["batch_eligible"]:
            raise BoundaryError(
                f"refused to batch-confirm {cid}: not batch-eligible "
                f"(triage={cand['triage']}, risk={cand['risk']}, relation={cand['relation_kind']}, "
                f"freshness={cand['freshness']}). High-risk, conflicting or stale items need individual review."
            )
        if lock_map is not None:
            expected_fp = lock_map.get(cid)
            if expected_fp is None or expected_fp != cand["hashes"]["confirmation_fingerprint"]:
                raise QualityGateError(
                    f"candidate {cid} changed since the review snapshot (locked hash mismatch); nothing was recorded."
                )
        planned.append(
            {
                "candidate_id": cid,
                "action": action,
                "title": cand["title"],
                "scope": cand["scope"],
                "evidence_hash": cand["hashes"]["evidence_hash"],
                "scope_hash": cand["hashes"]["scope_hash"],
                "policy_hash": cand["hashes"]["policy_hash"],
                "related_decision_version": cand["hashes"]["related_decision_version"],
                "confirmation_fingerprint": cand["hashes"]["confirmation_fingerprint"],
            }
        )

    digest = batch_confirmation_digest(project_id, run_dir.name, planned)
    show(_batch_screen(project_id, run_dir.name, planned, digest))
    typed = ask(f"Type the first {CONFIRM_LENGTH} characters of confirmation_sha256 to record: ")
    if not isinstance(typed, str) or typed.strip() != digest[:CONFIRM_LENGTH]:
        raise BoundaryError("the typed hash does not match the batch review; nothing was recorded.")

    with _locked(root, project_id) as folder:
        # Re-read reconciliation.json under lock to catch concurrent modifications during TTY prompt.
        fresh_rec = records.read_json(rec_path)
        fresh_by_id = {c["id"]: c for c in fresh_rec["candidates"]}
        for item in planned:
            fresh_cand = fresh_by_id.get(item["candidate_id"])
            if (
                fresh_cand is None
                or fresh_cand["hashes"]["confirmation_fingerprint"]
                != item["confirmation_fingerprint"]
            ):
                raise QualityGateError(
                    f"candidate {item['candidate_id']} changed while the screen was shown; nothing was recorded."
                )
            if item["action"] == "confirm" and not fresh_cand["batch_eligible"]:
                raise BoundaryError(
                    f"candidate {item['candidate_id']} is no longer batch-eligible; nothing was recorded."
                )

        ledger = load_confirmations(root, project_id)
        for item in planned:
            ledger["entries"][item["candidate_id"]] = {
                "candidate_id": item["candidate_id"],
                "action": item["action"],
                "responder": responder,
                "confirmed_at": now,
                "run_id": run_dir.name,
                "evidence_hash": item["evidence_hash"],
                "scope_hash": item["scope_hash"],
                "policy_hash": item["policy_hash"],
                "related_decision_version": item["related_decision_version"],
                "confirmation_fingerprint": item["confirmation_fingerprint"],
                "promoted_to_approved": False,
            }
        ledger["updated_at"] = now
        records.validate("spec-reconciliation", ledger, "confirmations_ledger")
        _atomic_write_json(paths.child(folder, CONFIRMATIONS_FILE), ledger)

    return {
        "schema_version": records.SCHEMA_VERSION,
        "project_id": project_id,
        "run_id": run_dir.name,
        "responder": responder,
        "recorded_at": now,
        "confirmation_sha256": digest,
        "promoted_to_approved": False,
        "items": [
            {
                "candidate_id": item["candidate_id"],
                "action": item["action"],
                "confirmation_fingerprint": item["confirmation_fingerprint"],
            }
            for item in planned
        ],
    }
