"""Command line for agent-eval.

Commands: detect, fixtures draft, next, agent-guide, init, demo, run, mcp-user, regrade, traces, matrix,
html, validate, compare, doctor, suite, list, calibrate.

Exit codes: 0 ok, 1 a fixture failed or errored (or regressed, for `compare`),
2 usage, fixture, suite, report, calibration-pack or scaffold error. Nothing here
prints a traceback unless `--verbose` is on.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import sys
import traceback
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from importlib import resources
from pathlib import Path
from typing import Any, cast

from agent_eval import __version__, fixture_reference, usage
from agent_eval.calibrate import (
    CalibrationError,
    calibrate,
    key_path_for,
    prepare,
    read_key,
    read_pack,
    render_text,
    write_pack,
)
from agent_eval.client import HttpAgent
from agent_eval.command import Command
from agent_eval.comment import (
    build_comment,
    by_id,
    diff_cell,
    fixture_change_note,
    identity_conflicts,
    pass_k_comparison,
    pass_k_lines,
    regressed_fixtures,
)
from agent_eval.detect import detect
from agent_eval.doctor import PROBE_TASK, run_doctor
from agent_eval.drafts import draft
from agent_eval.fixtures import CardBinding, Expectation, Fixture, FixtureError, load_fixtures
from agent_eval.html_report import write_html
from agent_eval.init import (
    CLI_FRAMEWORKS,
    FRAMEWORKS,
    InitError,
    init_coding_agent,
    init_project,
    pack_catalog,
    pack_choices,
)
from agent_eval.judge import JUDGE_CHOICES, JUDGE_ENV, SOFT, Judge, judge_configuration, select_judges
from agent_eval.matrix import MatrixError, parse_targets, write_matrix
from agent_eval.mcp_user import serve
from agent_eval.next_steps import actions
from agent_eval.pack_catalog import render_pack_catalog
from agent_eval.protocol import Agent
from agent_eval.redact import find_credentials, redact
from agent_eval.regrade import RegradeError, regrade
from agent_eval.report import FixtureResult, build_report, is_failing, summary_line, write_report
from agent_eval.runner import RunOptions, run_suite
from agent_eval.simulated_user import SCRIPTED_POLICY_VERSION
from agent_eval.stats import FEW_TRIALS
from agent_eval.suites import freeze, load_suite_fixtures
from agent_eval.trace_import import import_traces
from agent_eval.traces import grade_traces

HEADERS_ENV = "AGENT_EVAL_HEADERS"


class CliError(Exception):
    """A usage-level problem; printed as one line, exit 2."""


def _add_target(parser: argparse.ArgumentParser) -> None:
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--cmd", help="command with {task} or task on stdin")
    target.add_argument("--agent-url", help="base URL of an agent speaking the HTTP contract")
    target.add_argument(
        "--agent",
        metavar="MODULE:ATTR",
        help="in-process agent: an object implementing Agent, or a zero-arg callable returning one",
    )
    parser.add_argument(
        "--env",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="local environment override for --agent or --cmd (repeatable)",
    )
    parser.add_argument("--cmd-shell", action="store_true", help="interpret --cmd with the shell")
    directory = parser.add_mutually_exclusive_group()
    directory.add_argument("--cwd", type=Path, help="working directory for --cmd")
    directory.add_argument("--workspace", choices=("fresh",), help="seed a new --cmd directory per attempt")
    parser.add_argument("--keep-workspaces", action="store_true", help="retain fresh command directories")
    parser.add_argument("--final", choices=("stdout", "last-message"), default="stdout")
    parser.add_argument(
        "--header",
        action="append",
        default=[],
        metavar="'Name: value'",
        help=f"HTTP header for --agent-url (repeatable; also ${HEADERS_ENV} as a JSON object)",
    )


def _add_source(parser: argparse.ArgumentParser) -> argparse._MutuallyExclusiveGroup:
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--fixtures", type=Path, help="directory of YAML fixtures (default: fixtures/)")
    source.add_argument("--suite", type=Path, help="suite manifest written by `suite freeze`")
    return source


def _add_judges(parser: argparse.ArgumentParser, *, default: str) -> None:
    parser.add_argument(
        "--judge",
        choices=JUDGE_CHOICES,
        default=default,
        help=(
            f"model judge: auto (${JUDGE_ENV}, else api with ANTHROPIC_API_KEY, else openai with "
            "OPENAI_API_KEY, else none), none (rubric only, the gate), api (Anthropic, ANTHROPIC_API_KEY), "
            "claude-code (`claude -p`, subscription), codex (`codex exec`, subscription), "
            "claude-agent-sdk (the package if installed, else claude-code), openai / groq / gemini / "
            "openrouter (OpenAI-compatible, <PROVIDER>_API_KEY), ollama (http://localhost:11434, no key). "
            f"Default: {default}"
        ),
    )
    parser.add_argument(
        "--judge-cmd",
        metavar="'CMD ARGS...'",
        help="model judge: run this command (shell words; {system} / {prompt} placeholders, else stdin)",
    )
    parser.add_argument(
        "--judge-url",
        metavar="URL",
        help="model judge: POST URL/chat/completions (OpenAI shape); needs --judge-model",
    )
    parser.add_argument(
        "--judge-model",
        metavar="MODEL",
        help="model id for --judge-url; overrides the default of api/openai/groq/gemini/openrouter/ollama",
    )
    parser.add_argument(
        "--judge-key-env",
        metavar="VAR",
        help="variable holding the bearer key for --judge-url (default: no key sent); overrides a preset's",
    )
    parser.add_argument("--no-llm-judge", action="store_true", help="same as --judge none")


def build_parser() -> argparse.ArgumentParser:
    """The `agent-eval` argument parser with every subcommand."""
    parser = argparse.ArgumentParser(prog="agent-eval", description="Black-box evals for LLM agents.")
    parser.add_argument("--version", action="version", version=f"agent-eval-skeleton {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("agent-guide", help="print the coding agent workflow")
    scan = sub.add_parser("detect", help="inspect a project without running its code")
    scan.add_argument("path", nargs="?", type=Path, default=Path("."))
    scan.add_argument("--json", action="store_true", help="print compact JSON")
    fixtures = sub.add_parser("fixtures", help="describe or draft fixtures")
    actions = fixtures.add_subparsers(dest="action", required=True)
    schema = actions.add_parser("schema", help="print the fixture reference and examples")
    schema.add_argument("--json", action="store_true")
    starter = actions.add_parser("draft")
    starter.add_argument("--from", dest="source", type=Path, required=True)
    starter.add_argument("--out", type=Path, required=True)
    steps = sub.add_parser("next", help="prioritize failed checks with transcript evidence")
    steps.add_argument("report", nargs="?", type=Path, default=Path("out"))
    steps.add_argument("--json", action="store_true")
    init = sub.add_parser("init", help="scaffold a framework adapter or coding agent evaluation")
    init.add_argument("directory", nargs="?", type=Path, default=Path("."), help="where to write (default .)")
    target = init.add_mutually_exclusive_group(required=True)
    target.add_argument(
        "--coding-agent", choices=CLI_FRAMEWORKS, help="write command-mode fixtures and instructions"
    )
    target.add_argument(
        "--framework",
        choices=FRAMEWORKS,
        help="what agent.py is built for; `http` writes no adapter, your service speaks the contract",
    )
    init.add_argument("--name", help="agent name for identity and docs (default: the directory's name)")
    pack_help = (pack_choices() or "none found here").replace("%", "%%")
    init.add_argument(
        "--pack",
        metavar="DOMAIN|DIR",
        help=(
            "start from a fixture pack instead of the single first fixture: a name under the repository's "
            f"packs/ ({pack_help}) or a directory holding "
            "fixtures/*.yaml"
        ),
    )
    init.add_argument("--force", action="store_true", help="overwrite files that already exist")
    demo = sub.add_parser("demo", help="try doctor, run and compare offline with the bundled toy agent")
    demo.add_argument("--report", type=Path, default=Path("agent-eval-demo"), help="output directory")
    run = sub.add_parser("run", help="run every fixture against an agent and write a report")
    _add_target(run)
    _add_source(run)
    run.add_argument("--report", type=Path, default=Path("out"), help="output directory")
    run.add_argument(
        "--verify-url", help="base URL for fixture verifier GETs (default: AGENT_EVAL_VERIFY_URL)"
    )
    run.add_argument("--timeout", type=float, default=30.0, help="seconds to wait per run")
    run.add_argument(
        "--repeat", type=int, default=1, metavar="N", help="run each fixture N times (default 1)"
    )
    run.add_argument("--pass-k", metavar="K[,K...]", help="report pass^k for the given trial counts")
    run.add_argument(
        "--jobs",
        type=int,
        default=1,
        metavar="N",
        help="run N fixtures at once (default 1; the report is identical, only faster)",
    )
    _add_judges(run, default="auto")
    run.add_argument("--verbose", action="store_true", help="print each failed check under its fixture")
    run.add_argument("--strict", action="store_true", help="exit 1 on partial as well as fail/error")
    run.add_argument(
        "--redact-tool-output",
        action="store_true",
        help="save tool_result outputs as {sha256, bytes} instead of their content",
    )
    run.add_argument("--json", action="store_true", help="print the summary as JSON instead of text")
    run.add_argument(
        "--summary-md",
        type=Path,
        metavar="FILE",
        help="also write the run as a pull-request comment in Markdown (what the GitHub Action posts)",
    )
    run.add_argument(
        "--link",
        metavar="URL",
        help="where the full report lives (a workflow run, an artifact); needs --summary-md",
    )
    traces = sub.add_parser("traces", help="import and grade existing agent traces")
    actions = traces.add_subparsers(dest="action", required=True)
    ingest = actions.add_parser("import", help="convert an OTLP export or JSONL events")
    ingest.add_argument("--format", choices=("otel", "jsonl"), required=True)
    ingest.add_argument("--in", dest="source", type=Path, required=True)
    ingest.add_argument("--out", type=Path, required=True)
    grade = actions.add_parser("grade", help="apply policies to imported traces")
    grade.add_argument("--from", dest="source", type=Path, required=True)
    grade.add_argument("--fixtures", type=Path, required=True)
    grade.add_argument("--report", type=Path, required=True)
    grade.add_argument("--strict", action="store_true", help="exit 1 on partial as well as fail/error")
    grade.add_argument("--json", action="store_true")
    _add_judges(grade, default="none")
    saved = sub.add_parser("regrade", help="grade saved transcripts with current fixtures and judges")
    saved.add_argument("--from", dest="source", type=Path, required=True, help="source report directory")
    saved.add_argument("--fixtures", type=Path, required=True)
    saved.add_argument("--report", type=Path, required=True, help="output directory")
    saved.add_argument("--strict", action="store_true", help="exit 1 on partial as well as fail/error")
    _add_judges(saved, default="none")
    matrix = sub.add_parser("matrix", help="run the same fixtures against several HTTP endpoints")
    matrix.add_argument("--target", action="append", metavar="NAME=URL", required=True)
    matrix.add_argument("--fixtures", type=Path, required=True)
    matrix.add_argument("--report", type=Path, required=True, help="output directory")
    matrix.add_argument("--timeout", type=float, default=30.0, help="seconds to wait per run")
    matrix.add_argument("--strict", action="store_true", help="exit 1 on partial as well as fail/error")
    for command in (run, saved, matrix, grade):
        command.add_argument("--prices", type=Path, help="YAML model rates in USD per million tokens")
    for command in (run, saved, matrix):
        command.add_argument("--html", action="store_true", help="also write a self-contained report.html")
    html = sub.add_parser("html", help="render a saved run, regrade or matrix as one HTML file")
    html.add_argument("report_dir", type=Path, metavar="REPORT_DIR")
    html.add_argument("--out", type=Path, metavar="FILE", help="default: REPORT_DIR/report.html")
    validate = sub.add_parser("validate", help="parse fixtures (or check a suite) without running anything")
    _add_source(validate)
    compare = sub.add_parser("compare", help="diff two report.json files; exit 1 on any regression")
    compare.add_argument("baseline", type=Path)
    compare.add_argument("current", type=Path)
    compare.add_argument(
        "--allow-removed", action="store_true", help="allow removal of baseline-passing fixtures"
    )
    for metric in ("cost", "latency"):
        compare.add_argument(
            f"--max-{metric}-increase",
            type=float,
            metavar="PCT",
            help=f"gate on percentage increase in {metric} (total USD or median seconds)",
        )
    compare.add_argument("--gate-pass-k", type=int, metavar="K", help="gate on a drop in pass^K")
    compare.add_argument("--max-pass-k-drop", metavar="D", help="allowed absolute drop in [0, 1] (default 0)")
    compare.add_argument(
        "--min-trials", type=int, metavar="M", help="minimum trials per fixture (at least K)"
    )
    compare.add_argument(
        "--allow-identity-change",
        action="store_true",
        help="compare even when the agents' name/version/build differ",
    )
    compare.add_argument(
        "--markdown",
        action="store_true",
        help="render a pull-request comment (what the GitHub Action posts) instead of the diff",
    )
    compare.add_argument("--out", type=Path, metavar="FILE", help="write the --markdown comment to FILE")
    compare.add_argument(
        "--link", metavar="URL", help="where the full report lives, for the comment's footer"
    )
    compare.add_argument("--strict", action="store_true", help="count partial as failing in the comment")
    compare.add_argument(
        "--json",
        action="store_true",
        help="print {regressed, regressions, identity_conflicts, summary, exit_code} as one JSON object",
    )
    mcp = sub.add_parser("mcp-user", help="serve scripted user tools on stdio")
    mcp.add_argument(
        "--session",
        type=Path,
        default=os.environ.get("AGENT_EVAL_MCP_CONFIG"),
        help="attempt config (default: $AGENT_EVAL_MCP_CONFIG)",
    )
    mcp.add_argument(
        "--no-elicitation",
        action="store_true",
        help="never ask the client to confirm a scripted answer (headless clients such as `claude -p`)",
    )
    doctor = sub.add_parser("doctor", help="probe the live contract or command telemetry")
    doctor.add_argument("--json", action="store_true")
    _add_target(doctor)
    doctor.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        help="seconds to wait for the probe's card and end (default 10)",
    )
    suite = sub.add_parser("suite", help="suite manifests")
    suite_sub = suite.add_subparsers(dest="suite_command", required=True)
    freeze_p = suite_sub.add_parser("freeze", help="pin every fixture of a directory by version and sha256")
    freeze_p.add_argument("--fixtures", type=Path, default=Path("fixtures"))
    freeze_p.add_argument("--out", type=Path, default=Path("suites/default.yaml"))
    freeze_p.add_argument("--name", help="suite name (default: the file stem)")
    listing = sub.add_parser("list", help="list fixtures or show the pack catalog")
    _add_source(listing).add_argument("--packs", action="store_true", help="show the fixture pack catalog")
    calibrate_p = sub.add_parser("calibrate", help="measure the LLM judge against blind human labels")
    calibrate_sub = calibrate_p.add_subparsers(dest="calibrate_command", required=True)
    prepare_p = calibrate_sub.add_parser(
        "prepare", help="write a blind labelling pack from a report, with the judge's votes in a separate key"
    )
    prepare_p.add_argument("report_dir", type=Path, help="directory written by `run --report`")
    _add_source(prepare_p)
    prepare_p.add_argument("--out", type=Path, default=Path("pack.jsonl"), help="pack path (JSONL)")
    prepare_p.add_argument("--seed", type=int, default=0, metavar="N", help="shuffle seed (default 0)")
    prepare_p.add_argument("--limit", type=int, metavar="N", help="keep the first N items after shuffling")
    report_p = calibrate_sub.add_parser(
        "report", help="agreement, Cohen's kappa and disagreements between the labelled pack and its key"
    )
    report_p.add_argument("pack", type=Path, help="the labelled pack (JSONL)")
    report_p.add_argument("--key", type=Path, help="answer key (default: <pack>.key.json next to the pack)")
    report_p.add_argument("--json", action="store_true", help="print the figures as one JSON object")
    return parser


def load_agent(spec: str) -> Agent:
    """Resolve `module:attr` to an Agent (instantiating a class or calling a factory)."""
    module_name, sep, attr = spec.partition(":")
    if not sep or not module_name or not attr:
        raise ValueError(f"--agent must look like module:attr, got {spec!r}")
    if os.getcwd() not in sys.path and "" not in sys.path:
        sys.path.insert(0, os.getcwd())
    obj: Any = importlib.import_module(module_name)
    for part in attr.split("."):
        obj = getattr(obj, part)
    if isinstance(obj, type) or not hasattr(obj, "start"):
        obj = obj()
    if not callable(getattr(obj, "start", None)):
        raise TypeError(f"{spec} does not implement Agent (no start() method)")
    return cast(Agent, obj)


def parse_headers(flags: Iterable[str], env: str | None) -> dict[str, str]:
    """Headers from $AGENT_EVAL_HEADERS (a JSON object) overridden by repeated --header 'Name: value'."""
    headers: dict[str, str] = {}
    if env:
        try:
            loaded = json.loads(env)
        except json.JSONDecodeError as exc:
            raise CliError(f"${HEADERS_ENV} is not valid JSON: {exc}") from exc
        if not isinstance(loaded, dict) or not all(isinstance(v, str) for v in loaded.values()):
            raise CliError(f"${HEADERS_ENV} must be a JSON object of string values")
        headers.update(loaded)
    for flag in flags:
        name, sep, value = flag.partition(":")
        if not sep or not name.strip():
            raise CliError(f"--header must look like 'Name: value', got {flag!r}")
        headers[name.strip()] = value.strip()
    return headers


def make_http_agent(base_url: str, headers: dict[str, str]) -> HttpAgent:
    """An `HttpAgent` for `--agent-url` carrying the `--header` / $AGENT_EVAL_HEADERS values."""
    return HttpAgent(base_url, headers=headers)


def build_agent(args: argparse.Namespace) -> Agent:
    """The agent named by `--agent-url` or `--agent`; usage problems become `CliError`."""
    headers = parse_headers(args.header, os.environ.get(HEADERS_ENV))
    if args.agent_url:
        return make_http_agent(args.agent_url, headers)
    if headers:
        print("note: --header only applies to --agent-url", file=sys.stderr)
    try:
        return load_agent(args.agent)
    except (ImportError, AttributeError, ValueError, TypeError) as exc:
        raise CliError(f"agent error: {exc}") from exc


def load_cases(args: argparse.Namespace) -> tuple[list[Fixture], dict[str, Any] | None]:
    """Fixtures from --suite or --fixtures (default fixtures/), plus the suite record for the report."""
    try:
        if args.suite:
            suite, fixtures = load_suite_fixtures(args.suite)
            return fixtures, {"name": suite.name, "version": suite.version}
        return load_fixtures(args.fixtures or Path("fixtures")), None
    except (FixtureError, OSError) as exc:
        raise CliError(f"fixture error: {exc}") from exc


def _failed_lines(result: FixtureResult, repeat: int) -> list[str]:
    lines = []
    for attempt in result.attempts:
        prefix = f"attempt {attempt.attempt}: " if repeat > 1 else ""
        if attempt.error:
            lines.append(f"{prefix}error — {attempt.error}")
        for finding in attempt.findings:
            lines.append(f"{prefix}finding {finding.kind} — {finding.detail}")
        for verdict in attempt.verdicts:
            for check in verdict.failed():
                soft = " (soft)" if check.severity == SOFT else ""
                lines.append(f"{prefix}{check.name}{soft} — {check.detail}")
            if verdict.blocked_by:
                lines.append(f"{prefix}blocked by missing capabilities: {', '.join(verdict.blocked_by)}")
    return lines


def model_judge_off_line(judges: Sequence[Judge], choice: str, fixtures: Sequence[Fixture]) -> str | None:
    """The one line `run` prints when no model judge is on, or None when one is.

    Names why (`--judge none`, or `auto` finding no key) and how many fixtures
    carry a `judge.question` that will therefore go unasked; the rubric judge
    still grades every one of them.
    """
    if len(judges) > 1:
        return None
    asking = sum(1 for f in fixtures if f.judge_question)
    why = (
        "--judge none"
        if choice == "none"
        else f"auto: no ANTHROPIC_API_KEY or OPENAI_API_KEY and ${JUDGE_ENV} unset; pass --judge to add one"
    )
    return (
        f"model judge: off ({why}); {asking} of {len(fixtures)} fixture(s) ask a judge.question, "
        "graded by the rubric judge only"
    )


def cmd_init(args: argparse.Namespace) -> int:
    """`init`: write the scaffold, print one line per file and the command to run next."""
    try:
        if args.coding_agent:
            if args.pack or args.name:
                raise InitError("--pack and --name require --framework")
            scaffold = init_coding_agent(args.directory, args.coding_agent, force=args.force)
        else:
            scaffold = init_project(
                args.directory, args.framework, args.name, force=args.force, pack=args.pack
            )
    except (InitError, FixtureError, OSError) as exc:
        raise CliError(f"init error: {exc}") from exc
    for path in scaffold.written:
        print(f"{'overwrote' if path in scaffold.overwritten else 'created':9s} {path}")
    print(f"\nnext: {scaffold.next_command}")
    return 0


def _select_judges(args: argparse.Namespace) -> tuple[list[Judge], str]:
    choice = "none" if args.no_llm_judge else args.judge
    try:
        judges = select_judges(
            choice, args.judge_cmd, url=args.judge_url, model=args.judge_model, key_env=args.judge_key_env
        )
    except ValueError as exc:
        raise CliError(f"judge error: {exc}") from exc
    return judges, choice


def _overrides(args: argparse.Namespace) -> dict[str, str]:
    if args.env and args.agent_url:
        raise CliError("--env requires a local --agent or --cmd")
    result = {}
    for flag in args.env:
        key, sep, value = flag.partition("=")
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", key):
            raise CliError("--env requires KEY=VALUE with a valid variable name")
        result[key] = value
    return result


@contextmanager
def _environment(overrides: dict[str, str]) -> Iterator[None]:
    previous = {key: os.environ.get(key) for key in overrides}
    try:
        os.environ.update(overrides)
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _public_env(overrides: dict[str, str]) -> dict[str, str]:
    sensitive = re.compile(r"key|secret|token|pass(word|wd)?|credential|auth|cookie|private|dsn", re.I)
    return {
        key: "[REDACTED]"
        if sensitive.search(key)
        or find_credentials(value)
        or re.search(r"(?i)bearer\s+|://[^/\s]+:[^/\s]+@", value)
        else value
        for key, value in overrides.items()
    }


def _target(args: argparse.Namespace, overrides: dict[str, str]) -> Agent | Command:
    if args.cmd is not None:
        if args.keep_workspaces and not args.workspace:
            raise CliError("--keep-workspaces requires --workspace fresh")
        return Command(
            args.cmd,
            args.cmd_shell,
            args.cwd,
            args.final,
            overrides,
            workspace=args.workspace or "shared",
            keep_workspaces=args.keep_workspaces,
        )
    if args.workspace or args.keep_workspaces:
        raise CliError("--workspace and --keep-workspaces require --cmd")
    if args.cmd_shell or args.cwd or args.final != "stdout":
        raise CliError("--cmd-shell, --cwd and --final require --cmd")
    return build_agent(args)


def _evaluate(
    agent: Agent | Command,
    label: str,
    fixtures: list[Fixture],
    judges: list[Judge],
    options: RunOptions,
    *,
    repeat: int = 1,
    jobs: int = 1,
    suite: dict[str, Any] | None = None,
    pass_k: tuple[int, ...] = (),
    prices: usage.Prices | None = None,
) -> tuple[dict[str, Any], list[FixtureResult]]:
    results = run_suite(agent, fixtures, judges, options, repeat=repeat, jobs=jobs)
    report = build_report(
        results,
        label,
        [j.name for j in judges],
        repeat,
        prices=prices,
        fixtures=fixtures,
        suite=suite,
        pass_k=pass_k,
        trial_config={
            "simulated_user": {"policy": "scripted", "version": SCRIPTED_POLICY_VERSION},
            "judges": [judge_configuration(j) for j in judges],
            "timeout": options.timeout,
            "jobs": jobs,
            "isolation_mode": "process" if isinstance(agent, Command) else "shared_agent",
            **(
                {"final": agent.final, "shell": agent.shell, "workspace": agent.workspace}
                if isinstance(agent, Command)
                else {}
            ),
        },
    )
    if isinstance(agent, Command):
        report["source"] = "command"
    return report, results


def cmd_html(args: argparse.Namespace) -> int:
    """Render an existing report without loading an agent or fixtures."""
    try:
        path = write_html(args.report_dir, args.out)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise CliError(f"HTML report error: {exc}") from exc
    print(f"Open {path}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """`run`: drive every fixture, write the report, print one line per fixture; exit 0/1."""
    if args.repeat < 1:
        raise CliError("--repeat must be at least 1")
    pass_k: tuple[int, ...] = ()
    if args.pass_k is not None:
        try:
            pass_k = tuple(sorted({int(k) for k in args.pass_k.split(",")}))
        except ValueError as exc:
            raise CliError("--pass-k requires comma-separated integers") from exc
        if not all(1 <= k <= args.repeat for k in pass_k):
            raise CliError("--pass-k values must be between 1 and --repeat")
    if args.jobs < 1:
        raise CliError("--jobs must be at least 1")
    if args.link and not args.summary_md:
        raise CliError("--link needs --summary-md")
    fixtures, suite = load_cases(args)
    if drafts := sorted(f.id for f in fixtures if f.draft):
        print("warning: draft fixtures need review: " + ", ".join(drafts), file=sys.stderr)
    overrides = _overrides(args)
    judges, choice = _select_judges(args)
    off_line = model_judge_off_line(judges, choice, fixtures)
    if off_line:
        print(off_line, file=sys.stderr if args.json else sys.stdout)
    options = RunOptions(
        timeout=args.timeout, verify_url=args.verify_url or os.environ.get("AGENT_EVAL_VERIFY_URL")
    )
    with _environment(overrides if args.agent else {}):
        report, results = _evaluate(
            _target(args, overrides),
            args.agent_url or args.agent or "command",
            fixtures,
            judges,
            options,
            prices=args.prices,
            repeat=args.repeat,
            jobs=args.jobs,
            suite=suite,
            pass_k=pass_k,
        )
    if overrides:
        report["trial_config"]["env"] = _public_env(overrides)
    write_report(args.report, report, results, fixtures, redact_tool_output=args.redact_tool_output)
    page = write_html(args.report, matrix=False) if args.html else args.report / "report.md"
    summary = report["summary"]
    failing = [r.fixture_id for r in results if is_failing(r.status, args.strict)]
    code = 1 if failing else 0
    if args.summary_md:
        written = _load_report(args.report / "report.json")  # the redacted record, as a reader would see it
        markdown, _ = build_comment(written, strict=args.strict, link=args.link)
        args.summary_md.parent.mkdir(parents=True, exist_ok=True)
        args.summary_md.write_text(markdown, encoding="utf-8")
    if args.json:
        print(
            json.dumps(
                {
                    "summary": summary,
                    "summary_line": summary_line(summary),
                    "fixtures": {r.fixture_id: r.status for r in results},
                    "identity": report["identity"],
                    "suite": suite,
                    "report": str(args.report / "report.md"),
                    "summary_md": str(args.summary_md) if args.summary_md else None,
                    "exit_code": code,
                },
                sort_keys=True,
            )
        )
        return code
    for result in sorted(results, key=lambda r: r.fixture_id):
        rate = f"  {result.passes}/{len(result.attempts)}" if args.repeat > 1 else ""
        hint = ""
        if result.status == "error":
            name = f"{result.fixture_id}.json" if args.repeat == 1 else f"{result.fixture_id}.<attempt>.json"
            hint = f"  -> see {args.report / 'transcripts' / name}"
        print(f"{result.status:8s} {result.fixture_id}{rate}{hint}")
        if args.verbose and result.status != "pass":
            for line in _failed_lines(result, args.repeat):
                print(f"         {line}")
    strict = " (--strict: partial counts as failing)" if args.strict and summary["partial"] else ""
    print(f"\n{summary_line(summary)}{strict} -> open {page}")
    if summary["error"]:
        print(
            f"{summary['error']} fixture(s) could not be judged: see the transcripts above", file=sys.stderr
        )
    return code


def cmd_traces(args: argparse.Namespace) -> int:
    """Convert production traces or apply offline policies."""
    try:
        if args.action == "import":
            manifest = import_traces(args.source, args.format, args.out)
            count = sum(len(t["warnings"]) for t in manifest["traces"])
            print(f"{len(manifest['traces'])} traces, {count} warnings -> {args.out / 'import.json'}")
            return 0
        if args.source.resolve() == args.report.resolve():
            raise ValueError("use a different directory for --report")
        judges, _ = _select_judges(args)
        report, results, cases = grade_traces(args.source, load_fixtures(args.fixtures), judges, args.prices)
        write_report(args.report, report, results, cases)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise CliError(f"traces error: {exc}") from exc
    code = int(any(is_failing(r.status, args.strict) for r in results))
    unmatched = len(report["unmatched"])
    if args.json:
        print(
            json.dumps(
                {
                    "summary": report["summary"],
                    "unmatched": unmatched,
                    "fixtures": {r.fixture_id: r.status for r in results},
                    "report": str(args.report / "report.md"),
                    "exit_code": code,
                },
                sort_keys=True,
            )
        )
    else:
        print(f"{summary_line(report['summary'])}, {unmatched} unmatched traces -> {args.report}")
    return code


def cmd_regrade(args: argparse.Namespace) -> int:
    """Reapply judges to saved transcripts and write a standard report."""
    if args.source.resolve() == args.report.resolve():
        raise CliError("regrade needs an output directory different from --from")
    try:
        fixtures = load_fixtures(args.fixtures)
        judges, _ = _select_judges(args)
        report, results = regrade(args.source, fixtures, judges, args.prices)
        write_report(args.report, report, results, fixtures)
        page = write_html(args.report, matrix=False) if args.html else args.report / "report.md"
    except (FixtureError, RegradeError, OSError) as exc:
        raise CliError(f"regrade error: {exc}") from exc
    print(f"{summary_line(report['summary'])} -> open {page}")
    return int(any(is_failing(r.status, args.strict) for r in results))


def cmd_matrix(args: argparse.Namespace) -> int:
    """Run each HTTP target through the standard runner and assemble a status matrix."""
    try:
        targets = parse_targets(args.target)
        fixtures = load_fixtures(args.fixtures)
        reports = {}
        judges = select_judges("none")
        for name, (url, token) in targets.items():
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            agent = make_http_agent(url, headers)
            with agent.session:
                report, results = _evaluate(
                    agent, name, fixtures, judges, RunOptions(timeout=args.timeout), prices=args.prices
                )
            write_report(args.report / name, report, results, fixtures)
            reports[name] = report
        write_matrix(args.report, reports)
        page = write_html(args.report, matrix=True) if args.html else args.report / "matrix.md"
    except (FixtureError, MatrixError, OSError) as exc:
        raise CliError(f"matrix error: {exc}") from exc
    print(f"{len(reports)} target(s), {len(fixtures)} fixture(s) -> open {page}")
    return int(any(is_failing(fx["status"], args.strict) for r in reports.values() for fx in r["fixtures"]))


def cmd_demo(args: argparse.Namespace) -> int:
    """Run the healthy and buggy agents, succeeding when the planted regression is found."""
    parser = build_parser()
    healthy = "agent_eval.demo_agent:healthy"
    buggy = "agent_eval.demo_agent:buggy"
    fixtures = Path(__file__).resolve().with_name("demo_fixtures")
    baseline, current = args.report / "healthy", args.report / "buggy"
    baseline_json, current_json = baseline / "report.json", current / "report.json"

    print("Doctor (healthy agent)")
    if cmd_doctor(parser.parse_args(["doctor", "--agent", healthy])):
        return 1
    run_flags = ["--fixtures", str(fixtures), "--judge", "none"]
    print("\nHealthy run")
    if cmd_run(parser.parse_args(["run", "--agent", healthy, "--report", str(baseline), *run_flags])):
        return 1

    print("\nPlanted bug: unavailable metrics are reported as zero")
    cmd_run(parser.parse_args(["run", "--agent", buggy, "--report", str(current), *run_flags]))
    code = cmd_compare(
        parser.parse_args(
            [
                "compare",
                str(baseline_json),
                str(current_json),
                "--markdown",
                "--out",
                str(args.report / "comparison.md"),
            ]
        )
    )
    before, after = _load_report(baseline_json), _load_report(current_json)
    expected = "refuse-unavailable-data"
    if (
        code != 1
        or regressed_fixtures(before, after) != [expected]
        or by_id(after)[expected]["status"] != "fail"
    ):
        print("demo error: expected only the unavailable-data fixture to fail", file=sys.stderr)
        return 1
    print(f"\nOpen {args.report / 'comparison.md'} to see what changed.")
    print("Next: agent-eval init --framework custom")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    """`validate`: load the fixtures (or check a suite's pins) and print one line each."""
    fixtures, suite = load_cases(args)
    for fixture in fixtures:
        print(f"ok  {fixture.id}  v{fixture.version}  ({fixture.path.name})")
    if suite:
        print(
            f"suite {suite['name']} v{suite['version']}: {len(fixtures)} fixture(s) match their pinned hashes"
        )
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    """`list`: show the pack catalog or list fixtures in a directory or suite."""
    if args.packs:
        try:
            packs = pack_catalog()
        except (FixtureError, OSError) as exc:
            raise CliError(f"pack catalog error: {exc}") from exc
        if packs:
            print(render_pack_catalog(packs))
        else:
            print("No packs found. See docs/packs.md in the source repository.")
        return 0
    fixtures, _ = load_cases(args)
    for fixture in fixtures:
        print(f"{fixture.id}  v{fixture.version}  {fixture.title}")
        if fixture.behaviour:
            print(f"    behaviour: {fixture.behaviour}")
    print(f"\n{len(fixtures)} fixture(s) in {args.suite or args.fixtures or Path('fixtures')}")
    return 0


def cmd_suite(args: argparse.Namespace) -> int:
    """`suite freeze`: pin every fixture of a directory by version and sha256."""
    try:
        suite = freeze(args.fixtures, args.out, args.name)
    except (FixtureError, OSError) as exc:
        raise CliError(f"suite error: {exc}") from exc
    print(f"wrote {args.out}: suite {suite.name} v{suite.version}, {len(suite.fixtures)} fixture(s) pinned")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    """`doctor`: probe the agent's conformance and print one `ok|fail|skip` line per probe; exit 0/1."""
    overrides = _overrides(args)
    with _environment(overrides if args.agent else {}):
        return _probe_target(_target(args, overrides), args)


def _probe_target(agent: Agent | Command, args: argparse.Namespace) -> int:
    if isinstance(agent, Command):
        probe = Fixture(
            "doctor",
            "Doctor",
            PROBE_TASK,
            {},
            (CardBinding("approval", "approve"),),
            Expectation(),
            None,
            Path("."),
        )
        transcript = agent.record(probe, args.timeout)
        data = transcript.command or {}
        if "workspace_path" in data:
            print(f"Workspace: {data['workspace_path']}")
        count = data.get("span_count", 0)
        print(f"{'ok' if count else 'fail'}  OTLP spans: {count}")
        print("GenAI attributes: " + (", ".join(data.get("gen_ai_attributes", [])) or "none"))
        print("MCP simulator called: " + ("yes" if transcript.cards() else "no"))
        for finding in transcript.findings:
            print(f"fail  {finding.kind}: {finding.detail}")
        return int(not count or bool(transcript.findings))
    report = run_doctor(agent, timeout=args.timeout)
    code = int(not report.ok)
    if args.json:
        payload = dict(ok=report.ok, probes=report.probes, exit_code=code)
        print(json.dumps(redact(payload), sort_keys=True))
    else:
        print(report)
    return code


def _load_report(path: Path) -> dict[str, Any]:
    report = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(report, dict) or not isinstance(report.get("fixtures"), list):
        raise TypeError(f"{path} is not a report.json (no fixtures list)")
    for fx in report["fixtures"]:
        if not isinstance(fx, dict) or "id" not in fx or "status" not in fx:
            raise TypeError(f"{path}: every fixture needs an id and a status")
    return report


def compare_reports(
    baseline: dict[str, Any], current: dict[str, Any], *, allow_removed: bool = False
) -> tuple[list[str], bool]:
    """Markdown lines describing status changes, and whether any of them is a regression.

    The shared regression rule also covers removed baseline passes unless allowed.
    When both reports repeated every fixture, the difference in
    pass rate comes with a Newcombe 95% interval; it is informational and never
    decides the result.
    """
    base, cur = by_id(baseline), by_id(current)
    repeats = int(baseline.get("repeat", 1)), int(current.get("repeat", 1))
    with_intervals = min(repeats) >= 2
    lines: list[str] = []
    regressions = set(regressed_fixtures(baseline, current, allow_removed=allow_removed))
    changed = [fid for fid in sorted(base) if fid in cur and base[fid]["status"] != cur[fid]["status"]]
    if changed:
        head = "| Fixture | Baseline | Current | |" + (" Δ pass rate (95%) |" if with_intervals else "")
        lines += [head, "|---|---|---|---|" + ("---|" if with_intervals else "")]
        for fid in changed:
            regression = base[fid]["status"] == "pass"
            label = (
                "regression" if regression else ("improvement" if cur[fid]["status"] == "pass" else "changed")
            )
            row = f"| {fid} | {base[fid]['status']} | {cur[fid]['status']} | {label} |"
            if with_intervals:
                row += f" {diff_cell(base[fid], cur[fid])} |"
            lines.append(row)
    for fid in sorted(set(cur) - set(base)):
        regression = cur[fid]["status"] != "pass"
        lines.append(f"- new fixture `{fid}`: {cur[fid]['status']}" + (" (regression)" if regression else ""))
    for fid in sorted(set(base) - set(cur)):
        label = " (regression)" if fid in regressions else ""
        lines.append(f"- removed fixture `{fid}` (was {base[fid]['status']}){label}")
    for fid in sorted(set(base) & set(cur)):
        note = fixture_change_note(
            fid,
            base[fid],
            cur[fid],
            regraded=bool(baseline.get("regraded_from") or current.get("regraded_from")),
        )
        if note:
            lines.append(f"- {note}")
    if with_intervals and min(repeats) < FEW_TRIALS:
        lines.append(
            f"- intervals over {repeats[0]} and {repeats[1]} attempts: "
            "too few trials for an interval to mean much"
        )
    if not lines:
        lines.append(f"No status changes across {len(cur)} fixture(s).")
    return lines, bool(regressions)


def cmd_compare(args: argparse.Namespace) -> int:
    """`compare`: diff two report.json files; exit 1 on a regression, 2 on an identity mismatch.

    `--markdown` renders the pull-request comment instead (to stdout, or to `--out`);
    `--json` prints the verdict as one object. With either, an identity mismatch
    is reported inside the output and still exits 2, so a CI step can post it.
    """
    if args.json and args.markdown and not args.out:
        raise CliError("--json and --markdown both print to stdout; pass --out FILE for the Markdown")
    if args.out and not args.markdown:
        raise CliError("--out needs --markdown")
    k = args.gate_pass_k
    min_trials = args.min_trials if args.min_trials is not None else 1
    if k is None and (args.max_pass_k_drop is not None or args.min_trials is not None):
        raise CliError("--max-pass-k-drop and --min-trials need --gate-pass-k")
    if k is not None and (k < 1 or min_trials < 1):
        raise CliError("--gate-pass-k and --min-trials must be at least 1")
    try:
        max_drop = Decimal(args.max_pass_k_drop if args.max_pass_k_drop is not None else "0")
    except InvalidOperation as exc:
        raise CliError("--max-pass-k-drop must be a number between 0 and 1") from exc
    if not max_drop.is_finite() or not 0 <= max_drop <= 1:
        raise CliError("--max-pass-k-drop must be a number between 0 and 1")
    try:
        baseline, current = _load_report(args.baseline), _load_report(args.current)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise CliError(f"report error: {exc}") from exc
    conflicts = identity_conflicts(baseline, current)
    mismatch = bool(conflicts) and not args.allow_identity_change
    if mismatch and k is None and not (args.markdown or args.json):
        raise CliError(
            "identity mismatch: the reports come from different agents ("
            + "; ".join(conflicts)
            + "); pass --allow-identity-change to compare them anyway"
        )
    lines, _ = compare_reports(baseline, current, allow_removed=args.allow_removed)
    regressions = regressed_fixtures(baseline, current, allow_removed=args.allow_removed)
    comparison = None
    incomparable = False
    if k is not None:
        comparison = pass_k_comparison(baseline, current, k, Fraction(max_drop), min_trials)
        rows = comparison["fixtures"]
        incomparable = any(row["verdict"] == "incomparable" for row in rows)
        regressions = sorted(set(regressions) | {row["id"] for row in rows if row["verdict"] == "regression"})
        lines += ["", *pass_k_lines(comparison)]
    for metric in ("cost", "latency"):
        limit = getattr(args, f"max_{metric}_increase")
        if limit is not None and not usage.number(limit):
            raise CliError(f"--max-{metric}-increase must be a finite nonnegative percentage")
    changes = usage.compare(baseline, current, args.max_cost_increase, args.max_latency_increase)
    lines += ["", *usage.comparison_lines(changes)]
    regressed = bool(regressions) or any(row["verdict"] == "regression" for row in changes.values())
    code = 2 if mismatch or incomparable else (1 if regressed else 0)
    if args.markdown:
        markdown, _ = build_comment(
            current,
            baseline,
            strict=args.strict,
            link=args.link,
            conflicts=conflicts if mismatch else None,
            pass_k_gate=comparison,
            changes=changes,
            allow_removed=args.allow_removed,
        )
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(markdown, encoding="utf-8")
        else:
            print(markdown, end="")
    if args.json:
        print(
            json.dumps(
                {
                    **({"pass_k_gate": comparison} if comparison is not None else {}),
                    "metrics": changes,
                    "regressed": regressed,
                    "regressions": regressions,
                    "identity_conflicts": conflicts,
                    "summary": summary_line(current["summary"]) if current.get("summary") else None,
                    "markdown": str(args.out) if args.out else None,
                    "exit_code": code,
                },
                sort_keys=True,
            )
        )
    elif not args.markdown or args.out:
        if conflicts and not mismatch:
            print("note: comparing different agents (" + "; ".join(conflicts) + ")")
        if mismatch:
            print("identity mismatch: the reports come from different agents (" + "; ".join(conflicts) + ")")
        print("\n".join(lines))
        verdict = "comparison incomplete" if code == 2 else ("regression" if regressed else "no regression")
        print(f"\nRESULT: {verdict}")
    return code


def cmd_calibrate(args: argparse.Namespace) -> int:
    """`calibrate prepare|report`: blind pack out of a report, then agreement with the judge's key."""
    try:
        if args.calibrate_command == "prepare":
            if args.limit is not None and args.limit < 1:
                raise CliError("--limit must be at least 1")
            fixtures, _ = load_cases(args)
            items, key, notes = prepare(args.report_dir, fixtures, seed=args.seed, limit=args.limit)
            for note in notes:
                print(f"note: {note}", file=sys.stderr)
            key_path = write_pack(args.out, items, key)
            print(
                f'wrote {args.out}: {len(items)} item(s) to label (fill in "label" with yes or no); '
                f"the judge's votes are in {key_path}, keep it closed until the labels are done"
            )
            return 0
        result = calibrate(read_pack(args.pack), read_key(args.key or key_path_for(args.pack)))
    except CalibrationError as exc:
        raise CliError(f"calibration error: {exc}") from exc
    if args.json:
        print(json.dumps(result.to_dict(), sort_keys=True))
    else:
        print("\n".join(render_text(result)))
    return 0


def cmd_mcp_user(args: argparse.Namespace) -> int:
    """Start the stdio server for the current command attempt."""
    if not args.session or not args.session.is_file():
        raise CliError("mcp-user needs --session FILE or AGENT_EVAL_MCP_CONFIG")
    return serve(args.session, elicitation=not args.no_elicitation)


def cmd_guide(args: argparse.Namespace) -> int:
    """Print the packaged guide verbatim."""
    print(resources.files("agent_eval").joinpath("AGENTS.md").read_text(encoding="utf-8"), end="")
    return 0


def cmd_detect(args: argparse.Namespace) -> int:
    """Inspect source without importing it."""
    print(json.dumps(detect(args.path), sort_keys=True, indent=None if args.json else 2))
    return 0


def cmd_fixtures(args: argparse.Namespace) -> int:
    """Print the reference or generate editable cases."""
    if args.action == "schema":
        if args.json:
            print(json.dumps(fixture_reference.reference()))
        else:
            print(fixture_reference.markdown(), end="")
        return 0
    for path in draft(args.source, args.out):
        print(f"created   {path}")
    return 0


def cmd_next(args: argparse.Namespace) -> int:
    """Explain failures without running the agent."""
    items = actions(args.report, _load_report(args.report / "report.json"))
    if args.json:
        print(json.dumps(items, sort_keys=True))
    elif not items:
        print("No outstanding checks.")
    else:
        for item in items:
            print(f"{item['fixture']} (attempt {item['attempt']}) {item['check']} — {item['detail']}")
            print(f"  {item['excerpt']}\n  {item['cause']}")
            if item["locations"]:
                print("  See " + ", ".join(item["locations"]))
    return 0


COMMANDS = {
    "mcp-user": cmd_mcp_user,
    "agent-guide": cmd_guide,
    "detect": cmd_detect,
    "fixtures": cmd_fixtures,
    "next": cmd_next,
    "init": cmd_init,
    "demo": cmd_demo,
    "html": cmd_html,
    "run": cmd_run,
    "regrade": cmd_regrade,
    "traces": cmd_traces,
    "matrix": cmd_matrix,
    "validate": cmd_validate,
    "compare": cmd_compare,
    "doctor": cmd_doctor,
    "suite": cmd_suite,
    "list": cmd_list,
    "calibrate": cmd_calibrate,
}


def main(argv: list[str] | None = None) -> int:
    """Entry point: dispatch the subcommand and turn every error into one line and an exit code."""
    args = build_parser().parse_args(argv)
    try:
        if getattr(args, "prices", None):
            try:
                args.prices = usage.load_prices(args.prices)
            except ValueError as exc:
                raise CliError(f"--prices: {exc}") from exc
        return COMMANDS[args.command](args)
    except CliError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - the harness itself must never dump a traceback on the user
        if getattr(args, "verbose", False):
            traceback.print_exc()
        print(
            f"harness error: {type(exc).__name__}: {exc} (re-run with --verbose for the traceback)",
            file=sys.stderr,
        )
        return 2
