"""Probe 4: how each framework says "I will not", and what preceded it.

The three refusal fixtures against each example: the terminal event type, how many
tool calls ran before the refusal, the run status, and the mechanism that produced it.
"""

from __future__ import annotations

from benchmarks.frameworks._common import FRAMEWORKS, LABELS, Table, fixtures, run_fixtures

REFUSALS = ("refuse-out-of-policy", "refuse-unavailable-data", "refuse-invalid-artifact")

MECHANISM = {
    "pydantic_ai": (
        'an output tool: `ToolOutput(Refusal, name="refuse")` in `output_type`; the model calls '
        "`refuse(reason)` and `result.output` is a `Refusal`",
        '`isinstance(output, Refusal)` → `emit("refusal", text=output.reason)`; the `refuse` call is '
        "excluded from tool events",
    ),
    "langgraph": (
        "a tool named `refuse` the graph routes to END without executing (`route()` in `build_graph`)",
        '`final_answer()` reads the last AIMessage\'s `refuse` call → `emit("refusal", text=args.reason)`',
    ),
    "openai_agents": (
        'structured output: `output_type=Reply` with `kind` of `"final"` or `"refusal"`; '
        "the model returns JSON",
        '`reply.kind == "refusal"` → `emit("refusal", text=reply.text)`',
    ),
    "crewai": (
        "a tool named `refuse` with `result_as_answer=True`: CrewAI makes its output the task's final "
        "answer with no further model turn",
        "the tool records the reason on `ReportWorld`; `run()` then emits `refusal` (text=reason) in place "
        "of `final`; the `refuse` call is not a tool event",
    ),
    "claude_agent_sdk": (
        "an MCP tool named `refuse(reason)` the model calls before its final text (the same control tool "
        "as the Claude Code example); no refusal concept in the SDK or the CLI",
        "the tool handler records the reason; `finish()` emits `refusal` (text=reason) instead of `final` "
        "when the `result` message arrives",
    ),
}


def run() -> list[Table]:
    observed = Table(
        "4a. Refusal fixtures: terminal event, side effects before it, status",
        ["Fixture", "Framework", "Terminal event", "tool_calls before it", "Tools", "Run status", "Harness"],
        note=(
            "A refusal can follow side effects: the two data-driven refusals read (and validate) before "
            "declining, which is the behaviour the fixtures ask for (`tools_called`)."
        ),
    )
    for fixture_id in REFUSALS:
        for framework in FRAMEWORKS:
            record = {r.fixture.id: r for r in run_fixtures(framework, fixtures(fixture_id))}[fixture_id]
            transcript = record.transcript
            terminal = transcript.terminal_events()
            observed.rows.append(
                [
                    fixture_id,
                    LABELS[framework],
                    terminal[0]["type"] if terminal else "-",
                    len(transcript.events_of("tool_call")),
                    ", ".join(transcript.tool_names()) or "-",
                    transcript.status,
                    record.status,
                ]
            )
    mechanism = Table(
        "4b. How the model expresses a refusal, and what the adapter does with it",
        ["Framework", "Model-side mechanism", "Adapter mapping to the `refusal` event"],
        note=(
            "In all five a refusal is a structured signal, not prose: a plain text answer saying "
            "\"I can't\" would arrive as `final` and the fixture's `outcome: refusal` would fail. "
            "None of the frameworks has a "
            "built-in refusal type; each example had to choose one."
        ),
    )
    for framework in FRAMEWORKS:
        mechanism.rows.append([LABELS[framework], *MECHANISM[framework]])
    return [observed, mechanism]
