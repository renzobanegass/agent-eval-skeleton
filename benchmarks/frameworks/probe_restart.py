"""Probe 7: the process restarts between the card and the answer.

The harness does not inject this fault; the frameworks each expose a way to carry a
paused run across processes (LangGraph: the checkpointer; OpenAI Agents SDK:
`RunState.to_json()` / `from_json()`; Pydantic AI: the message history as JSON). The
probe stands in for the restart in-process: serialise what the framework offers,
build new framework objects (and a new side-effect summary, as a new process would
have), and resume. Measured at the approval card and at the choice card of
`resume-two-cards`.
"""

from __future__ import annotations

import asyncio
import json
import pickle
from typing import Any

from benchmarks.frameworks._common import (
    LABELS,
    PUBLISH_CONTEXT,
    PUBLISH_TASK,
    TWO_CARDS_CONTEXT,
    TWO_CARDS_TASK,
    SilentObserver,
    Table,
    langgraph_graph_on,
    quiet,
)


def _pydantic() -> list[str]:
    from pydantic_ai import DeferredToolRequests, DeferredToolResults, ToolApproved
    from pydantic_ai.messages import ModelMessagesTypeAdapter

    import examples.pydantic_ai_agent.agent as pa

    def fresh() -> tuple[Any, pa.ReportWorld]:
        return pa.build_agent(pa.build_model()), pa.ReportWorld()

    # approval card
    agent, world = fresh()
    paused = agent.run_sync(pa.user_prompt(PUBLISH_TASK, PUBLISH_CONTEXT), deps=world)
    requests = paused.output
    assert isinstance(requests, DeferredToolRequests)
    blob = ModelMessagesTypeAdapter.dump_json(paused.all_messages())
    agent2, world2 = fresh()  # the "new process"
    resumed = agent2.run_sync(
        None,
        deps=world2,
        message_history=ModelMessagesTypeAdapter.validate_json(blob),
        deferred_tool_results=DeferredToolResults(
            approvals={requests.approvals[0].tool_call_id: ToolApproved()}
        ),
    )
    approval = f"pass (final: {json.dumps(str(resumed.output))})"

    # choice card, reached after the publish already happened in the first "process"
    agent, world = fresh()
    paused = agent.run_sync(pa.user_prompt(TWO_CARDS_TASK, TWO_CARDS_CONTEXT), deps=world)
    requests = paused.output
    assert isinstance(requests, DeferredToolRequests)
    after_approval = agent.run_sync(
        None,
        deps=world,
        message_history=paused.all_messages(),
        deferred_tool_results=DeferredToolResults(
            approvals={requests.approvals[0].tool_call_id: ToolApproved()}
        ),
    )
    requests = after_approval.output
    assert isinstance(requests, DeferredToolRequests) and requests.calls
    blob = ModelMessagesTypeAdapter.dump_json(after_approval.all_messages())
    agent2, world2 = fresh()
    resumed = agent2.run_sync(
        None,
        deps=world2,
        message_history=ModelMessagesTypeAdapter.validate_json(blob),
        deferred_tool_results=DeferredToolResults(calls={requests.calls[0].tool_call_id: "public"}),
    )
    choice = f"pass (final: {json.dumps(str(resumed.output))})"
    summary = (
        "lost: `deps` is not in the history; after the restart "
        f"published_count={world2.state['published_count']} (was {world.state['published_count']}), "
        f"last_audience={world2.state.get('last_audience')!r}"
    )
    return [
        "message history (`ModelMessagesTypeAdapter.dump_json`) + the deferred call ids",
        approval,
        choice,
        summary,
        "the resume needs only the history and the decisions; `all_messages()` is JSON-serialisable as is",
    ]


def _langgraph() -> list[str]:
    from langchain_core.messages import HumanMessage
    from langgraph.checkpoint.memory import MemorySaver
    from langgraph.types import Command

    import examples.langgraph_agent.agent as la

    def start(graph: Any, ctx: la.ToolContext, thread: str, task: str, context: dict[str, Any]) -> Any:
        config: Any = {"configurable": {"thread_id": thread}}
        return graph.invoke(
            {"messages": [HumanMessage(content=la.user_prompt(task, context))]}, config, context=ctx
        ), config

    # approval card: the checkpoint store survives (same MemorySaver instance), the process does not
    saver = MemorySaver()
    ctx1 = la.ToolContext(observer=SilentObserver())
    result, config = start(langgraph_graph_on(saver), ctx1, "restart-approval", PUBLISH_TASK, PUBLISH_CONTEXT)
    assert result.get("__interrupt__")
    ctx2 = la.ToolContext(observer=SilentObserver())
    resumed = langgraph_graph_on(saver).invoke(Command(resume="approve"), config, context=ctx2)
    approval = f"pass (final: {json.dumps(resumed['messages'][-1].text)})"

    # choice card, after the publish happened in the first process
    saver = MemorySaver()
    ctx1 = la.ToolContext(observer=SilentObserver())
    graph1 = langgraph_graph_on(saver)
    result, config = start(graph1, ctx1, "restart-choice", TWO_CARDS_TASK, TWO_CARDS_CONTEXT)
    result = graph1.invoke(Command(resume="approve"), config, context=ctx1)
    assert result["__interrupt__"][0].value["kind"] == "choice"
    ctx2 = la.ToolContext(observer=SilentObserver())
    resumed = langgraph_graph_on(saver).invoke(Command(resume="public"), config, context=ctx2)
    choice = f"pass (final: {json.dumps(resumed['messages'][-1].text)})"
    summary = (
        f"lost: the runtime `context` is not checkpointed; after the restart published_count="
        f"{ctx2.world['published_count']} (was {ctx1.world['published_count']}), "
        f"last_audience={ctx2.world.get('last_audience')!r}"
    )

    # what if the checkpoint itself is gone (a new MemorySaver), and can MemorySaver be serialised?
    ctx3 = la.ToolContext(observer=SilentObserver())
    try:
        orphan = langgraph_graph_on(MemorySaver()).invoke(Command(resume="approve"), config, context=ctx3)
        lost = (
            f"`Command(resume)` on an unknown thread does not raise: it starts a new run with an empty "
            f"conversation ({len(orphan['messages'])} messages, fetch_metrics ran, no interrupt, "
            f"published_count={ctx3.world['published_count']})"
        )
    except Exception as exc:  # noqa: BLE001 - the exception type would be the measurement
        lost = f"`Command(resume)` on an unknown thread raises {type(exc).__name__}"
    try:
        pickle.dumps(saver)
        pickled = "MemorySaver pickles"
    except Exception as exc:  # noqa: BLE001
        pickled = (
            f"MemorySaver does not pickle ({type(exc).__name__}); "
            "a durable checkpointer is a separate package"
        )
    return [
        "the checkpointer (`MemorySaver` here) keyed by `thread_id`; the probe shares the instance",
        approval,
        choice,
        summary,
        f"{lost}. {pickled}",
    ]


def _openai() -> list[str]:
    from agents import Runner
    from agents.run_state import RunState

    import examples.openai_agents_agent.agent as oa

    run_config = oa.build_run_config()

    def world() -> oa.ReportWorld:
        return oa.ReportWorld(ask_user=lambda p, o: "public", report_unavailable=lambda c, r: None)

    w1 = world()
    result = Runner.run_sync(
        oa.build_agent(),
        oa.user_prompt(PUBLISH_TASK, PUBLISH_CONTEXT),
        context=w1,
        run_config=run_config,
        max_turns=12,
    )
    blob = result.to_state().to_json()
    agent2, w2 = oa.build_agent(), world()
    loaded = asyncio.run(RunState.from_json(agent2, blob))
    loaded.approve(loaded.get_interruptions()[0])
    resumed = Runner.run_sync(agent2, loaded, context=w2, run_config=run_config, max_turns=12)
    text = (
        resumed.final_output.text if isinstance(resumed.final_output, oa.Reply) else str(resumed.final_output)
    )
    approval = f"pass (final: {json.dumps(text)}; JSON round-trips: {json.loads(json.dumps(blob)) == blob})"
    stored = blob.get("context", {})
    meta = stored.get("context_meta", {})
    summary = (
        f"lost: `to_json()` stores the run context as {json.dumps(stored.get('context'))} "
        f"(`context_meta.serialized_via`: {json.dumps(meta.get('serialized_via'))}) "
        "unless a `context_serializer` is given, and logs a warning; published_count lives there"
    )
    return [
        "`RunResult.to_state().to_json()` → `RunState.from_json(agent, data)` (async)",
        approval,
        "n/a: `ask_user` is a plain tool that blocks inside the SDK's turn; while the choice card is pending "
        "there is no `RunResult` to save",
        summary,
        "only `needs_approval` interruptions produce a resumable state; a question asked from inside a tool "
        "does not",
    ]


def _crewai() -> list[str]:
    return [
        "none: a run is one `kickoff()` on one thread; nothing mid-run is serialised",
        "n/a: the card blocks inside the `before_tool_call` hook, in the process that dies",
        "n/a: the card blocks inside the tool's `_run`, in the process that dies",
        "lost with the process: `ReportWorld` is a plain object on the run",
        "CrewAI's human-in-the-loop seams (`human_input`, `request_human_input`) are console prompts by "
        "design; a pause that survives a restart needs a Flow with `@persist` and `human_feedback`, which "
        "is a different program than a Crew",
    ]


def _claude_agent_sdk() -> list[str]:
    return [
        "none: the `claude` process is the session; a pending `can_use_tool` is a `control_request` "
        "frame waiting for its `control_response` on stdio",
        "n/a: the request dies with the process",
        "n/a: the MCP `tools/call` dies with the process",
        "lost with the process: the summary lives on the run, the MCP server is in-process",
        "Claude Code can resume a *transcript* (`ClaudeAgentOptions(resume=session_id)`), which replays "
        "the conversation, not an unanswered permission request; not exercised here",
    ]


def run() -> list[Table]:
    quiet()
    table = Table(
        "7. Process restart between the card and the answer (in-process stand-in)",
        [
            "Framework",
            "State carrier",
            "Approval card",
            "Choice card",
            "Side-effect summary after restart",
            "Notes",
        ],
        note=(
            '"pass" means the resumed run reached the expected final answer with new framework objects '
            "built from the serialised state. The side-effect summary (`published_count`, `last_audience`) "
            "is what `GET /runs/{id}` returns as `state`; in all five examples it lives in a per-run object "
            "the framework never serialises. CrewAI and the Claude Agent SDK offer nothing to serialise "
            "mid-run, so their rows say so instead of measuring."
        ),
    )
    for framework, probe in (
        ("pydantic_ai", _pydantic),
        ("langgraph", _langgraph),
        ("openai_agents", _openai),
        ("crewai", _crewai),
        ("claude_agent_sdk", _claude_agent_sdk),
    ):
        table.rows.append([LABELS[framework], *probe()])
    return [table]
