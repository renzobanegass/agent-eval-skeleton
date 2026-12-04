"""Command line: `agent-eval run ...`, `agent-eval validate ...`, `agent-eval compare ...`."""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from pathlib import Path
from typing import Any

from agent_eval.client import HttpAgent
from agent_eval.fixtures import FixtureError, load_fixtures
from agent_eval.judge import default_judges
from agent_eval.protocol import Agent
from agent_eval.report import build_report, write_report
from agent_eval.runner import RunOptions, run_suite


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agent-eval", description="Black-box evals for LLM agents.")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run every fixture against an agent and write a report")
    target = run.add_mutually_exclusive_group(required=True)
    target.add_argument("--agent-url", help="base URL of an agent speaking the HTTP contract")
    target.add_argument("--agent", metavar="MODULE:ATTR",
                        help="in-process agent: an object implementing Agent, or a zero-arg callable returning one")
    run.add_argument("--fixtures", type=Path, default=Path("fixtures"), help="directory of YAML fixtures")
    run.add_argument("--report", type=Path, default=Path("out"), help="output directory")
    run.add_argument("--timeout", type=float, default=30.0, help="seconds to wait per run")
    run.add_argument("--repeat", type=int, default=1, metavar="N", help="run each fixture N times (default 1)")
    run.add_argument("--no-llm-judge", action="store_true", help="never use the LLM judge, even with a key")
    validate = sub.add_parser("validate", help="parse fixtures without running anything")
    validate.add_argument("--fixtures", type=Path, default=Path("fixtures"))
    compare = sub.add_parser("compare", help="diff two report.json files; exit 1 on any regression")
    compare.add_argument("baseline", type=Path)
    compare.add_argument("current", type=Path)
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
        raise ValueError(f"{spec} does not implement Agent (no start() method)")
    return obj


def cmd_run(args: argparse.Namespace) -> int:
    try:
        fixtures = load_fixtures(args.fixtures)
    except (FixtureError, OSError) as exc:
        print(f"fixture error: {exc}", file=sys.stderr)
        return 2
    if args.repeat < 1:
        print("--repeat must be at least 1", file=sys.stderr)
        return 2
    try:
        agent: Agent = HttpAgent(args.agent_url) if args.agent_url else load_agent(args.agent)
    except (ImportError, AttributeError, ValueError, TypeError) as exc:
        print(f"agent error: {exc}", file=sys.stderr)
        return 2
    judges = default_judges(allow_llm=not args.no_llm_judge)
    results = run_suite(agent, fixtures, judges, RunOptions(timeout=args.timeout), repeat=args.repeat)
    report = build_report(results, args.agent_url or args.agent, [j.name for j in judges], args.repeat)
    write_report(args.report, report, results)
    for result in sorted(results, key=lambda r: r.fixture_id):
        rate = f"  {result.passes}/{len(result.attempts)}" if args.repeat > 1 else ""
        print(f"{result.status:8s} {result.fixture_id}{rate}")
    summary = report["summary"]
    print(f"\n{summary['total']} fixtures: {summary['pass']} pass, {summary['fail']} fail, "
          f"{summary['finding']} finding, {summary['error']} error -> {args.report / 'report.md'}")
    return 0 if summary["pass"] == summary["total"] else 1


def cmd_validate(args: argparse.Namespace) -> int:
    try:
        fixtures = load_fixtures(args.fixtures)
    except (FixtureError, OSError) as exc:
        print(f"fixture error: {exc}", file=sys.stderr)
        return 2
    for fixture in fixtures:
        print(f"ok  {fixture.id}  ({fixture.path.name})")
    return 0


def _statuses(path: Path) -> dict[str, str]:
    report = json.loads(path.read_text(encoding="utf-8"))
    return {fx["id"]: fx["status"] for fx in report["fixtures"]}


def compare_reports(baseline: dict[str, str], current: dict[str, str]) -> tuple[list[str], bool]:
    """Markdown lines describing status changes, and whether any of them is a regression.

    A regression is a fixture that passed in the baseline and does not now, or a
    new fixture that does not pass. Improvements and removals are reported only.
    """
    lines: list[str] = []
    regressed = False
    changed = [fid for fid in sorted(baseline) if fid in current and baseline[fid] != current[fid]]
    if changed:
        lines += ["| Fixture | Baseline | Current | |", "|---|---|---|---|"]
        for fid in changed:
            regression = baseline[fid] == "pass"
            regressed |= regression
            label = "regression" if regression else ("improvement" if current[fid] == "pass" else "changed")
            lines.append(f"| {fid} | {baseline[fid]} | {current[fid]} | {label} |")
    for fid in sorted(set(current) - set(baseline)):
        regression = current[fid] != "pass"
        regressed |= regression
        lines.append(f"- new fixture `{fid}`: {current[fid]}" + (" (regression)" if regression else ""))
    for fid in sorted(set(baseline) - set(current)):
        lines.append(f"- removed fixture `{fid}` (was {baseline[fid]})")
    if not lines:
        lines.append(f"No status changes across {len(current)} fixture(s).")
    return lines, regressed


def cmd_compare(args: argparse.Namespace) -> int:
    try:
        baseline, current = _statuses(args.baseline), _statuses(args.current)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"report error: {exc}", file=sys.stderr)
        return 2
    lines, regressed = compare_reports(baseline, current)
    print("\n".join(lines))
    print("\nRESULT: regression" if regressed else "\nRESULT: no regression")
    return 1 if regressed else 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return {"run": cmd_run, "validate": cmd_validate, "compare": cmd_compare}[args.command](args)
