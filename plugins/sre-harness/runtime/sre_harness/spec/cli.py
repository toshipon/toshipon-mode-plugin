"""`sre-harness spec <stage>`."""

import json
import sys
import time
from pathlib import Path

from .. import guard, llm, paths, privacy, records
from ..errors import EXIT_OK, EXIT_QUALITY, BoundaryError, InputError
from ..github.fixture import FixtureTransport
from ..github.prfile import SOURCE_KIND, PrFileTransport
from ..github.rest import GhTransport, Limiter
from ..knowledge import context as knowledge_context
from . import analyze as analyze_stage
from . import audit as audit_stage
from . import extract as extract_stage
from . import ingest as ingest_stage
from . import patch as patch_stage
from . import reconcile as reconcile_stage
from . import report as report_stage

# Injected so tests can drive rate-limit waits without waiting.
clock = time.time
sleep = time.sleep

MAX_WAIT = 900
ANALYZE_SENDING = (
    "note: --backend claude sends default-branch Markdown that names no id, the registry's "
    "titles, and the semantic-conflict candidates (PR numbers, titles, values) to Anthropic "
    "through the Claude CLI (no tools, no MCP servers, auth mode {mode})."
)
AUDIT_SENDING = (
    "note: --backend claude sends the run's findings, PR numbers and titles, the registry, the "
    "trace links and the document sections to Anthropic through the Claude CLI (no tools, no "
    "MCP servers, auth mode {mode}), in a call of its own."
)
SENDING = (
    "note: --backend claude sends the run's document sections (Markdown, ADRs, minutes, PR "
    "bodies and comments, Slack and Confluence exports) to Anthropic through the Claude CLI "
    "(no tools, no MCP servers, auth mode {mode})."
)


def _ingest(args, env, out):
    transport, source = None, {"kind": "files"}
    if args.pr_file is not None:
        if args.host is not None:
            raise InputError("--host is GitHub's; --pr-file names no server.")
        transport, source = PrFileTransport(Path(args.pr_file)), {"kind": SOURCE_KIND}
    elif args.fixture is not None:
        transport, source = FixtureTransport(Path(args.fixture)), {"kind": "fixture"}
    elif args.auth_env is not None:
        # The token is read before anything else; an empty variable stops here, unsent.
        token = guard.read_token(args.auth_env, env)
        transport = GhTransport(token, host=args.host, env=env)
        source = {"kind": "github", "auth_env": args.auth_env}
    if args.host is not None:
        source["host"] = args.host
    limiter = Limiter(clock, sleep, MAX_WAIT)
    summary = ingest_stage.ingest(Path(args.manifest), transport, limiter, source, env)
    print(json.dumps(summary, indent=2), file=out)
    return EXIT_OK if summary["status"] == "complete" else EXIT_QUALITY


def _session(args, run_dir, env, notice=None):
    low, high = guard.CLAUDE_TIMEOUT
    if not low <= args.timeout <= high:
        raise InputError(f"--timeout must be {low}-{high} seconds.")
    session = llm.Session(
        run_dir,
        args.backend,
        auth_mode=args.auth_mode,
        max_run_budget_usd=args.max_run_budget_usd,
        max_call_budget_usd=args.max_call_budget_usd,
        deny_terms=privacy.load_deny_terms(args.deny_terms_file),
        timeout=args.timeout,
        model=args.model,
        env=env,
        answers=args.answers,
    )
    if args.backend == "claude":
        print((notice or SENDING).format(mode=args.auth_mode), file=sys.stderr)
    return session


def _extract(args, env, out):
    run_dir = paths.open_run(paths.state_root(env), args.run)
    summary = extract_stage.extract(run_dir, _session(args, run_dir, env))
    print(json.dumps(summary, indent=2, ensure_ascii=False), file=out)
    return EXIT_OK


def _repo(value):
    owner, _, name = value.partition("/")
    # The guard's own patterns check the names before they reach a path or a request.
    guard.rest_path("pulls", {"owner": owner, "repo": name})
    return owner, name


def _analyze(args, env, out):
    root = paths.state_root(env)
    run_dir = paths.open_run(root, args.run)
    owner, name = _repo(args.repo)
    transport, source, token = _sources(args, env, owner, name)
    session = None
    if args.backend is not None:
        session = _session(args, run_dir, env, ANALYZE_SENDING)
    elif args.answers is not None:
        raise InputError("--answers is for --backend file; give --backend or drop it.")
    context = {
        "transport": transport,
        "limiter": Limiter(clock, sleep, MAX_WAIT),
        "repo": (owner, name),
        "source": source,
        "token": token,
        "host": args.host,
        "root": root,
        "default_branch": args.default_branch,
        "session": session,
    }
    summary, code = analyze_stage.analyze(run_dir, context)
    print(json.dumps(summary, indent=2, ensure_ascii=False), file=out)
    return code


def _audit(args, env, out):
    run_dir = paths.open_run(paths.state_root(env), args.run)
    if not paths.child(run_dir, "findings.json").is_file():
        raise InputError("the run has no findings yet: run `spec analyze` first.")
    session = _session(args, run_dir, env, AUDIT_SENDING)
    value, code = audit_stage.audit(run_dir, session, args.max_iterations)
    print(json.dumps(audit_stage.summary(value), indent=2), file=out)
    return code


def _report(args, env, out):
    root = paths.state_root(env)
    run_dir = paths.open_run(root, args.run)
    value, _ = report_stage.report(run_dir, root)
    if args.format == "evaluator-output":
        print(json.dumps(report_stage.evaluator_output(value), indent=2), file=out)
    else:
        counts = {}
        for item in value["findings"]:
            counts[item["kind"]] = counts.get(item["kind"], 0) + 1
        summary = {
            "run_id": value["run_id"],
            "status": value["status"],
            "findings": counts,
            "patches": [item["id"] for item in value["patches"]],
            "patch_rejections": len(value["patch_rejections"]),
            "audit": value["audit"]["status"],
            "files": ["impact-report.json", "impact-report.md", "patches/"],
        }
        print(json.dumps(summary, indent=2), file=out)
    return EXIT_QUALITY if report_stage.blocked(value) else EXIT_OK


def _sources(args, env, owner, name):
    """(transport, git source, token) from --auth-env, or from --fixture or --pr-file with
    --git-source. The token is read before anything else; an empty variable stops here, unsent."""
    if args.auth_env is not None:
        token = guard.read_token(args.auth_env, env)
        if args.git_source is not None:
            raise InputError(
                "--git-source is for --fixture and --pr-file runs; with --auth-env git fetches "
                "from the GitHub host."
            )
        transport = GhTransport(token, host=args.host, env=env)
        return transport, f"https://{args.host or 'github.com'}/{owner}/{name}.git", token
    given = "--pr-file" if args.pr_file is not None else "--fixture"
    if args.pr_file is not None and args.host is not None:
        raise InputError("--host is GitHub's; --pr-file names no server.")
    if args.git_source is None:
        raise InputError(f"{given} needs --git-source <absolute path of a local repository>.")
    local = Path(args.git_source)
    if not local.is_absolute() or not local.is_dir():
        raise InputError(f"--git-source must be an absolute directory: {args.git_source}")
    if args.pr_file is not None:
        return PrFileTransport(Path(args.pr_file), f"{owner}/{name}"), str(local), None
    return FixtureTransport(Path(args.fixture)), str(local), None


def _check_patch(args, env, out):
    root = paths.state_root(env)
    if args.auth_env is not None:
        guard.read_token(args.auth_env, env)  # an empty variable stops before anything else
    name = patch_stage.patch_id(args.patch)
    run_dir = paths.open_run(root, args.run)
    findings = paths.child(run_dir, "findings.json")
    if not findings.is_file():
        raise InputError("the run has no findings yet: run `spec analyze` first.")
    owner, repo = _repo(records.read_json(findings)["repo"])
    transport, source, token = _sources(args, env, owner, repo)
    context = {
        "transport": transport,
        "limiter": Limiter(clock, sleep, MAX_WAIT),
        "source": source,
        "token": token,
        "root": root,
        "host": args.host,
    }
    output, code = patch_stage.check(run_dir, name, context)
    print(json.dumps(output, indent=2, ensure_ascii=False), file=out)
    return code


def _is_terminal(stream):
    try:
        return bool(stream.isatty())
    except (AttributeError, OSError, ValueError):
        return False


def _reconcile(args, env, out):
    root = paths.state_root(env)
    run_dir = paths.open_run(root, args.run)
    task = knowledge_context.load(args.task_file) if args.task_file is not None else None
    report, _, code = reconcile_stage.reconcile(
        run_dir,
        root,
        args.project,
        principal_name=args.principal,
        previous_run_id=args.previous_run,
        policy_file=args.policy_file,
        enqueue_decisions=args.enqueue_decisions,
        task_context=task,
    )
    summary = {
        "run_id": report["run_id"],
        "project_id": report["project_id"],
        "previous_run_id": report["previous_run_id"],
        "status": report["status"],
        "policy_hash": report["policy"]["policy_hash"],
        "metrics": report["metrics"],
        "files": ["reconciliation.json", "reconciliation.md"],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False), file=out)
    return code


def _reconcile_confirm(args, env, out):
    if not (_is_terminal(sys.stdin) and _is_terminal(out)):
        raise BoundaryError(
            "spec reconcile-confirm needs a terminal on stdin and stdout; it does not run "
            "from a pipe or a non-interactive shell. Nothing was recorded."
        )
    root = paths.state_root(env)
    run_dir = paths.open_run(root, args.run)
    result = reconcile_stage.confirm_batch(
        run_dir,
        root,
        args.project,
        responder=args.responder,
        confirm_ids=args.confirm or (),
        defer_ids=args.defer or (),
        exclude_ids=args.exclude or (),
        reject_ids=args.reject or (),
        lock_file=args.lock_file,
        ask=input,
        show=lambda text: print(text, file=out),
        env=env,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False), file=out)
    return EXIT_OK


def _llm_arguments(parser, required):
    parser.add_argument(
        "--backend",
        required=required,
        choices=llm.BACKENDS,
        help="claude sends document text to Anthropic; stub is fixed rules, no model; file "
        "reads answers the calling session wrote (--answers) and sends nothing",
    )
    parser.add_argument(
        "--answers",
        help="required with file: directory the calling session writes answers to, one JSON "
        "file per prompt (<prompt sha256>.json); a missing answer writes its request into "
        "the run and stops with exit 1",
    )
    parser.add_argument("--auth-mode", choices=llm.AUTH_MODES, help="required with claude")
    parser.add_argument(
        "--max-run-budget-usd",
        type=float,
        help="required with claude: stop calling once the run's recorded spend reaches this",
    )
    parser.add_argument("--max-call-budget-usd", type=float, help="optional cap per claude call")
    parser.add_argument(
        "--deny-terms-file", help="terms that must not leave the machine; a hit stops with exit 3"
    )
    parser.add_argument("--model", help="model alias or id passed to the Claude CLI")
    parser.add_argument(
        "--timeout",
        type=int,
        default=llm.DEFAULT_TIMEOUT,
        help=f"seconds per claude call (default {llm.DEFAULT_TIMEOUT})",
    )


def register(groups):
    spec = groups.add_parser(
        "spec",
        help="specification consistency: ingest, extract, analyze, audit, report, reconcile",
    )
    stages = spec.add_subparsers(dest="stage", required=True)

    ingest = stages.add_parser("ingest", help="files and GitHub PRs to documents.jsonl")
    ingest.add_argument("--manifest", required=True, help="JSON manifest; paths are relative to it")
    source = ingest.add_mutually_exclusive_group()
    source.add_argument("--auth-env", help="variable holding a read-only token (GitHub entries)")
    source.add_argument("--fixture", help="directory of synthetic GitHub responses; no network")
    source.add_argument(
        "--pr-file",
        help="pull requests of any review platform as one JSON file "
        "(schemas/pr-input.schema.json); no network",
    )
    ingest.add_argument("--host", help="GitHub host, passed to gh as --hostname")
    ingest.set_defaults(handler=_ingest)

    extract = stages.add_parser("extract", help="documents to decisions.json, requirements.json")
    extract.add_argument("--run", required=True, help="run id printed by ingest")
    _llm_arguments(extract, required=True)
    extract.set_defaults(handler=_extract)

    analyze = stages.add_parser("analyze", help="registry, default branch, open PRs to findings")
    analyze.add_argument("--run", required=True, help="run id that `spec extract` filled")
    analyze.add_argument("--prs", required=True, choices=["open"], help="which PRs: open")
    analyze.add_argument("--repo", required=True, help="owner/name of the GitHub repository")
    source = analyze.add_mutually_exclusive_group(required=True)
    source.add_argument("--auth-env", help="variable holding a read-only token")
    source.add_argument("--fixture", help="directory of synthetic GitHub responses; no network")
    source.add_argument(
        "--pr-file",
        help="pull requests of any review platform as one JSON file "
        "(schemas/pr-input.schema.json); no network",
    )
    analyze.add_argument(
        "--git-source",
        help="with --fixture or --pr-file: absolute path of a local repository to fetch from "
        "(it holds the default branch and refs/pull/<n>/head of each open pull request)",
    )
    analyze.add_argument("--host", help="GitHub host, passed to gh as --hostname")
    analyze.add_argument("--default-branch", help="default branch name (else from the PR list)")
    _llm_arguments(analyze, required=False)
    analyze.set_defaults(handler=_analyze)

    audit = stages.add_parser(
        "audit", help="independent audit of the findings along eight axes, to audit.json"
    )
    audit.add_argument("--run", required=True, help="run id that `spec analyze` filled")
    _llm_arguments(audit, required=True)
    audit.add_argument(
        "--max-iterations",
        type=int,
        default=audit_stage.DEFAULT_ITERATIONS,
        help=(
            "backend calls in all, retries of refused answers included "
            f"(default {audit_stage.DEFAULT_ITERATIONS}, 1-{audit_stage.MAX_ITERATIONS})"
        ),
    )
    audit.set_defaults(handler=_audit)

    report = stages.add_parser("report", help="findings to impact-report.json and .md")
    report.add_argument("--run", required=True, help="run id that `spec analyze` filled")
    report.add_argument(
        "--format",
        choices=["summary", "evaluator-output"],
        default="summary",
        help="evaluator-output prints the v2 evaluator adapter JSON on stdout",
    )
    report.set_defaults(handler=_report)

    check = stages.add_parser(
        "check-patch",
        help="right before applying: re-read the head a patch is for and check it again",
    )
    check.add_argument("--run", required=True, help="run id that `spec report` filled")
    check.add_argument("--patch", required=True, help="patch id from impact-report.json (PT-0001)")
    source = check.add_mutually_exclusive_group(required=True)
    source.add_argument("--auth-env", help="variable holding a read-only token")
    source.add_argument("--fixture", help="directory of synthetic GitHub responses; no network")
    source.add_argument(
        "--pr-file",
        help="pull requests of any review platform as one JSON file "
        "(schemas/pr-input.schema.json); no network",
    )
    check.add_argument(
        "--git-source",
        help="with --fixture or --pr-file: absolute path of a local repository to fetch from "
        "(it holds the default branch and refs/pull/<n>/head of each open pull request)",
    )
    check.add_argument("--host", help="GitHub host, passed to gh as --hostname")
    check.set_defaults(handler=_check_patch)

    rec = stages.add_parser(
        "reconcile",
        help="reconcile decisions across PRs, reviews and docs into a project diff report",
    )
    rec.add_argument("--run", required=True, help="run id that `spec extract` filled")
    rec.add_argument("--project", required=True, help="project id (1-64 chars)")
    rec.add_argument(
        "--principal", help="principal from knowledge/config.json (fail-closed access)"
    )
    rec.add_argument("--previous-run", help="explicit previous run id to diff against")
    rec.add_argument(
        "--policy-file", help="optional JSON policy file (cannot bypass approval gates)"
    )
    rec.add_argument(
        "--enqueue-decisions",
        action="store_true",
        help="enqueue individual-decision items with indexed KN- evidence into knowledge/decisions/",
    )
    rec.add_argument(
        "--task-file", help="task-context JSON file (required with --enqueue-decisions)"
    )
    rec.set_defaults(handler=_reconcile)

    rec_confirm = stages.add_parser(
        "reconcile-confirm",
        help="confirm/defer/exclude/reject batch-eligible low-risk candidates at a terminal",
    )
    rec_confirm.add_argument("--run", required=True, help="run id that `spec reconcile` filled")
    rec_confirm.add_argument("--project", required=True, help="project id")
    rec_confirm.add_argument("--responder", required=True, help="person confirming the batch")
    rec_confirm.add_argument(
        "--confirm", action="append", metavar="DCN-ID", help="confirm candidate"
    )
    rec_confirm.add_argument("--defer", action="append", metavar="DCN-ID", help="defer candidate")
    rec_confirm.add_argument(
        "--exclude", action="append", metavar="DCN-ID", help="exclude candidate"
    )
    rec_confirm.add_argument("--reject", action="append", metavar="DCN-ID", help="reject candidate")
    rec_confirm.add_argument(
        "--lock-file",
        help="reconciliation.json or {DCN-id: confirmation_fingerprint} snapshot to detect drift",
    )
    rec_confirm.set_defaults(handler=_reconcile_confirm)
