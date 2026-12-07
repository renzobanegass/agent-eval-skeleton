"""Probe 1: after a card, does the framework re-run the tools that came before it?

Measured through the real harness against each example, with the example's guard on
(as shipped) and off. Counters: `fetch_metrics` body executions (counting METRICS),
`publish_report` executions (the tool's own `published_count`), `tool_call` events in
the transcript, and the harness status of the fixture.
"""

from __future__ import annotations

from typing import Any

from benchmarks.frameworks._common import FRAMEWORKS, LABELS, Record, Table, fixtures, run_fixtures

GUARDS: dict[str, tuple[str, dict[str, Any], str, dict[str, Any]]] = {
    "pydantic_ai": ("new_messages()", {}, "all_messages()", {"translate_all_messages": True}),
    "langgraph": ("memoise=True", {}, "memoise=False", {"memoise": False}),
    "openai_agents": ("events_from=hooks", {}, "events_from=new_items", {"events_from": "new_items"}),
    "crewai": ("cache=False", {}, "cache=True", {"tool_cache": True}),
    "claude_agent_sdk": (
        "can_use_tool for every call",
        {},
        "allowed_tools=[mcp__report]",
        {"preapprove_server": True},
    ),
}
SCENARIOS = ("publish-with-approval", "resume-two-cards")


def _row(framework: str, scenario: str, guard: str, record: Record) -> list[Any]:
    return [
        LABELS[framework],
        scenario,
        guard,
        record.fetch_runs,
        record.publish_runs,
        len(record.transcript.events_of("tool_call")),
        record.status,
    ]


def _failed_checks(record: Record) -> str:
    names = sorted(
        {c.name for v in record.result.attempts[0].verdicts for c in v.checks if not c.passed}
        | {f"finding:{f.kind}" for f in record.transcript.findings}
    )
    return ", ".join(names) if names else "-"


def run() -> list[Table]:
    executions = Table(
        "1a. Tool executions across a card, guard on (as shipped) and off",
        [
            "Framework",
            "Scenario",
            "Adapter guard",
            "fetch_metrics runs",
            "publish_report runs",
            "tool_call events",
            "Harness",
        ],
        note=(
            "Runs are tool-body executions counted outside the adapter; `tool_call events` is what the "
            "adapter emitted. LangGraph 'two interrupting calls in one turn' uses a scripted model that "
            "proposes `publish_report` and `ask_user` in the same turn (the `resume-two-cards` task), "
            "the only shape in which LangGraph's node replay can re-run a tool. CrewAI's guard is its "
            "tool cache (on by default), which these fixtures never exercise because no call repeats; "
            "the Claude Agent SDK's is permission routing: pre-approving the MCP server in "
            "`allowed_tools` means Claude Code never asks `can_use_tool`, so there is no card."
        ),
    )
    for framework in FRAMEWORKS:
        on_label, on_flags, off_label, off_flags = GUARDS[framework]
        on = {r.fixture.id: r for r in run_fixtures(framework, fixtures(*SCENARIOS), **on_flags)}
        off = {r.fixture.id: r for r in run_fixtures(framework, fixtures(*SCENARIOS), **off_flags)}
        for scenario in SCENARIOS:
            executions.rows.append(_row(framework, scenario, on_label, on[scenario]))
            executions.rows.append(_row(framework, scenario, off_label, off[scenario]))
    batched = fixtures("resume-two-cards")
    for memo, label in ((True, "memoise=True"), (False, "memoise=False")):
        record = run_fixtures("langgraph", batched, batched=True, memoise=memo)[0]
        executions.rows.append(_row("langgraph", "two interrupting calls in one turn", label, record))

    suite = Table(
        "1b. The whole suite with the guard off: what the harness notices",
        ["Framework", "Adapter guard", "pass", "partial", "fail", "Fixtures not passing (failed checks)"],
        note=(
            "The same twelve fixtures the examples pass as shipped. A `partial` is a soft check "
            "(`tool_results_paired`); a `fail` is a hard one (`cards_seen`, `tools_not_called`, ...)."
        ),
    )
    for framework in FRAMEWORKS:
        _, _, off_label, off_flags = GUARDS[framework]
        records = run_fixtures(framework, **off_flags)
        counts = {s: sum(1 for r in records if r.status == s) for s in ("pass", "partial", "fail")}
        detail = "; ".join(f"{r.fixture.id}: {_failed_checks(r)}" for r in records if r.status != "pass")
        suite.rows.append(
            [LABELS[framework], off_label, counts["pass"], counts["partial"], counts["fail"], detail or "-"]
        )
    return [executions, suite]
