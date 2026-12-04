"""Command line: `agent-eval run ...` and `agent-eval validate ...`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from agent_eval.client import AgentClient
from agent_eval.fixtures import FixtureError, load_fixtures
from agent_eval.judge import default_judges
from agent_eval.report import build_report, write_report
from agent_eval.runner import RunOptions, run_suite


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agent-eval", description="Black-box evals for LLM agents.")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run every fixture against an agent and write a report")
    run.add_argument("--agent-url", required=True, help="base URL of the agent under test")
    run.add_argument("--fixtures", type=Path, default=Path("fixtures"), help="directory of YAML fixtures")
    run.add_argument("--report", type=Path, default=Path("out"), help="output directory")
    run.add_argument("--timeout", type=float, default=30.0, help="seconds to wait per run")
    run.add_argument("--no-llm-judge", action="store_true", help="never use the LLM judge, even with a key")
    validate = sub.add_parser("validate", help="parse fixtures without running anything")
    validate.add_argument("--fixtures", type=Path, default=Path("fixtures"))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        fixtures = load_fixtures(args.fixtures)
    except (FixtureError, OSError) as exc:
        print(f"fixture error: {exc}", file=sys.stderr)
        return 2
    if args.command == "validate":
        for fixture in fixtures:
            print(f"ok  {fixture.id}  ({fixture.path.name})")
        return 0
    judges = default_judges(allow_llm=not args.no_llm_judge)
    client = AgentClient(args.agent_url)
    results, transcripts = run_suite(client, fixtures, judges, RunOptions(timeout=args.timeout))
    report = build_report(results, args.agent_url, [j.name for j in judges])
    write_report(args.report, report, transcripts)
    for result in sorted(results, key=lambda r: r.fixture_id):
        print(f"{result.status:8s} {result.fixture_id}")
    summary = report["summary"]
    print(f"\n{summary['total']} fixtures: {summary['pass']} pass, {summary['fail']} fail, "
          f"{summary['finding']} finding, {summary['error']} error -> {args.report / 'report.md'}")
    return 0 if summary["pass"] == summary["total"] else 1
