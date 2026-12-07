"""Probe 2: who stops a duplicated or conflicting card answer, the adapter kit or the framework?

2a goes through the harness (its `retry_card_answer` / `retry_card_answer_conflicting`
faults) and records the layer that answered. 2b bypasses the adapter entirely and
drives each framework's own resume API twice, from the same in-memory object and from
state loaded twice from its serialised form, then with a conflicting decision.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from benchmarks.frameworks._common import (
    FRAMEWORKS,
    LABELS,
    PUBLISH_CONTEXT,
    PUBLISH_TASK,
    Counter,
    SilentObserver,
    Table,
    counting_metrics,
    fixtures,
    langgraph_graph_on,
    quiet,
    run_fixtures,
)

FAULT_FIXTURES = {"publish-with-approval": "identical", "publish-conflicting-retry": "conflicting"}


def _reaction(retry: dict[str, Any]) -> str:
    reaction = str(retry.get("reaction", ""))
    return reaction.split(":")[0].strip() if reaction else "-"


def adapter_layer() -> Table:
    table = Table(
        "2a. Through the harness: the adapter kit answers the retry",
        ["Framework", "Fixture", "Retry", "Reaction", "Extra events", "publish_report runs", "Check"],
        note=(
            "The reaction comes from `InMemoryRun.answer()` in `agent_eval/adapters/memory.py`, before "
            "any framework code runs: an identical re-send is `already_answered`, a different answer is 409."
        ),
    )
    for framework in FRAMEWORKS:
        records = {r.fixture.id: r for r in run_fixtures(framework, fixtures(*FAULT_FIXTURES))}
        for fixture_id, kind in FAULT_FIXTURES.items():
            record = records[fixture_id]
            retries = [r for r in record.transcript.retries if r.get("kind", "identical") == kind]
            retry = retries[0] if retries else {}
            check = "retry_idempotent" if kind == "identical" else "retry_conflicting_rejected"
            table.rows.append(
                [
                    LABELS[framework],
                    fixture_id,
                    kind,
                    _reaction(retry),
                    len(retry.get("extra_event_seqs", [])),
                    record.publish_runs,
                    f"{check}: {record.check(check)}",
                ]
            )
    return table


# -- the frameworks alone -------------------------------------------------------------------


def _pydantic() -> list[str]:
    from pydantic_ai import DeferredToolRequests, DeferredToolResults, ToolApproved, ToolDenied
    from pydantic_ai.messages import ModelMessagesTypeAdapter
    from pydantic_ai.models.function import FunctionModel

    import examples.pydantic_ai_agent.agent as pa

    counter = Counter()

    def counting(messages: Any, info: Any) -> Any:
        counter.model_calls += 1
        return pa.scripted_model(messages, info)

    agent = pa.build_agent(FunctionModel(counting, model_name="scripted"))
    world = pa.ReportWorld()
    first = agent.run_sync(pa.user_prompt(PUBLISH_TASK, PUBLISH_CONTEXT), deps=world)
    requests = first.output
    assert isinstance(requests, DeferredToolRequests)
    call_id = requests.approvals[0].tool_call_id
    history = first.all_messages()
    approved = DeferredToolResults(approvals={call_id: ToolApproved()})

    # same in-memory inputs twice: the history list and the results object are plain values
    models = counter.model_calls
    second = agent.run_sync(None, deps=world, message_history=history, deferred_tool_results=approved)
    agent.run_sync(None, deps=world, message_history=history, deferred_tool_results=approved)
    same_object = (
        f"publish ran {world.state['published_count']}x, +{counter.model_calls - models} model calls"
    )

    # state serialised once, loaded twice (two processes answering the same card)
    blob = ModelMessagesTypeAdapter.dump_json(history)
    world2 = pa.ReportWorld()
    models = counter.model_calls
    for _ in range(2):
        loaded = ModelMessagesTypeAdapter.validate_json(blob)
        agent.run_sync(None, deps=world2, message_history=loaded, deferred_tool_results=approved)
    reloaded = f"publish ran {world2.state['published_count']}x, +{counter.model_calls - models} model calls"

    # conflicting: a denial after the approval already ran, from the stale history and from the updated one
    world3 = pa.ReportWorld()
    denied = DeferredToolResults(approvals={call_id: ToolDenied(pa.DENIED_MESSAGE)})
    agent.run_sync(None, deps=world3, message_history=history, deferred_tool_results=approved)
    flipped = agent.run_sync(None, deps=world3, message_history=history, deferred_tool_results=denied)
    try:
        agent.run_sync(None, deps=world3, message_history=second.all_messages(), deferred_tool_results=denied)
        updated = "accepted"
    except Exception as exc:  # noqa: BLE001 - the exception type is the measurement
        updated = f"raises {type(exc).__name__}"
    conflicting = (
        f"stale history: accepted, model told it was denied (final: {json.dumps(str(flipped.output))}); "
        f"updated history: {updated}"
    )
    return [same_object, reloaded, conflicting]


def _langgraph() -> list[str]:
    from langchain_core.messages import HumanMessage
    from langgraph.checkpoint.memory import MemorySaver
    from langgraph.types import Command

    import examples.langgraph_agent.agent as la

    counter = Counter()

    class CountingChat(la.ScriptedChatModel):
        def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None, **kw: Any) -> Any:
            counter.model_calls += 1
            return super()._generate(messages, stop, run_manager, **kw)

    def pause(saver: MemorySaver, thread: str) -> tuple[Any, la.ToolContext, Any]:
        graph = langgraph_graph_on(saver, CountingChat())
        ctx = la.ToolContext(observer=SilentObserver())
        config: Any = {"configurable": {"thread_id": thread}}
        first = {"messages": [HumanMessage(content=la.user_prompt(PUBLISH_TASK, PUBLISH_CONTEXT))]}
        assert graph.invoke(first, config, context=ctx).get("__interrupt__")
        return graph, ctx, config

    # the same graph object resumes twice
    graph, ctx, config = pause(MemorySaver(), "duplicate-same")
    graph.invoke(Command(resume="approve"), config, context=ctx)
    models, before = counter.model_calls, ctx.world["published_count"]
    again = graph.invoke(Command(resume="approve"), config, context=ctx)
    same_object = (
        f"publish ran {ctx.world['published_count']}x (+{ctx.world['published_count'] - before}), "
        f"+{counter.model_calls - models} model calls; returns the finished state "
        f"({len(again['messages'])} messages, no interrupt)"
    )

    # two graphs compiled on one checkpointer (two processes, one store), each resuming the thread
    saver = MemorySaver()
    _graph, ctx, config = pause(saver, "duplicate-shared")
    models = counter.model_calls
    worlds = []
    for _ in range(2):
        other = la.ToolContext(observer=SilentObserver())
        langgraph_graph_on(saver, CountingChat()).invoke(Command(resume="approve"), config, context=other)
        worlds.append(other.world["published_count"])
    reloaded = (
        f"publish ran {sum(worlds)}x in total ({worlds[0]} then {worlds[1]}), "
        f"+{counter.model_calls - models} model calls for both resumes"
    )

    # a different answer once the thread has finished
    graph, ctx, config = pause(MemorySaver(), "duplicate-conflict")
    graph.invoke(Command(resume="approve"), config, context=ctx)
    models = counter.model_calls
    flipped = graph.invoke(Command(resume="reject"), config, context=ctx)
    conflicting = (
        f"no-op: publish still {ctx.world['published_count']}x, +{counter.model_calls - models} model calls, "
        f"final unchanged ({json.dumps(flipped['messages'][-1].text)})"
    )
    return [same_object, reloaded, conflicting]


def _openai() -> list[str]:
    from agents import RunConfig, Runner
    from agents.models.interface import Model
    from agents.run_state import RunState

    import examples.openai_agents_agent.agent as oa

    counter = Counter()
    scripted = oa.ScriptedReportModel()

    class CountingModel(Model):
        async def get_response(self, *args: Any, **kwargs: Any) -> Any:
            counter.model_calls += 1
            return await scripted.get_response(*args, **kwargs)

        def stream_response(self, *args: Any, **kwargs: Any) -> Any:
            raise NotImplementedError

    class Provider(oa.ScriptedModelProvider):
        def get_model(self, model_name: str | None) -> Model:
            return CountingModel()

    run_config = RunConfig(model_provider=Provider(), tracing_disabled=True)
    agent = oa.build_agent()

    def world() -> oa.ReportWorld:
        return oa.ReportWorld(ask_user=lambda p, o: "public", report_unavailable=lambda c, r: None)

    def start(w: oa.ReportWorld) -> Any:
        return Runner.run_sync(
            agent,
            oa.user_prompt(PUBLISH_TASK, PUBLISH_CONTEXT),
            context=w,
            run_config=run_config,
            max_turns=12,
        )

    w1 = world()
    result = start(w1)
    state = result.to_state()
    blob = state.to_json()  # before any decision: what a store would hold while the card is pending
    state.approve(result.interruptions[0])
    Runner.run_sync(agent, state, context=w1, run_config=run_config, max_turns=12)
    models, before = counter.model_calls, w1.state["published_count"]
    Runner.run_sync(agent, state, context=w1, run_config=run_config, max_turns=12)
    same_object = (
        f"publish ran {w1.state['published_count']}x (+{w1.state['published_count'] - before}), "
        f"+{counter.model_calls - models} model calls (the object was advanced in place)"
    )

    w2 = world()
    models = counter.model_calls
    for _ in range(2):
        loaded = asyncio.run(RunState.from_json(agent, blob))
        loaded.approve(loaded.get_interruptions()[0])
        Runner.run_sync(agent, loaded, context=w2, run_config=run_config, max_turns=12)
    reloaded = f"publish ran {w2.state['published_count']}x, +{counter.model_calls - models} model calls"

    w3 = world()
    result = start(w3)
    state = result.to_state()
    item = result.interruptions[0]
    state.approve(item)
    state.reject(item, rejection_message=oa.DENIED_MESSAGE)
    flipped = Runner.run_sync(agent, state, context=w3, run_config=run_config, max_turns=12)
    text = (
        flipped.final_output.text if isinstance(flipped.final_output, oa.Reply) else str(flipped.final_output)
    )
    conflicting = (
        f"approve() then reject() before resuming: last decision wins, publish ran "
        f"{w3.state['published_count']}x (final: {json.dumps(text)})"
    )
    return [same_object, reloaded, conflicting]


def _crewai() -> list[str]:
    # CrewAI has no pause/resume: the approval is a `before_tool_call` hook and the question a tool,
    # both blocking inside `kickoff()`. There is no state object to resume twice or to contradict.
    return [
        "n/a: no resume API; the card blocks inside `kickoff()` (a `before_tool_call` hook or a tool's "
        "`_run`), so a second answer has nothing to resume",
        "n/a: a run is one `kickoff()`; CrewAI exposes no mid-run state to serialise (its memory and "
        "`@persist` are for Flows, between runs)",
        "n/a: the hook's `False` is consumed once; the only layer that can refuse a second answer is the "
        "adapter kit (2a)",
    ]


def _claude_agent_sdk() -> list[str]:
    # The permission decision is one `control_response` to one `control_request` on a live session.
    return [
        "n/a: `can_use_tool` answers one `control_request` inside a live `ClaudeSDKClient` session; the SDK "
        "has no call that replays it",
        "n/a: a session is one `claude` process; a pending permission request is a frame awaiting its "
        "reply on stdio and is not part of any serialised state",
        "n/a: one request, one reply; a second `POST .../cards/{id}` is refused by the adapter kit (2a) "
        "before it could reach the SDK",
    ]


def framework_layer() -> Table:
    quiet()
    table = Table(
        "2b. The framework alone (no adapter): resume twice, then contradict the answer",
        [
            "Framework",
            "Resume twice, same in-memory state",
            "Resume twice from state loaded twice",
            "Conflicting decision",
        ],
        note=(
            "Driven through each framework's own API with the scripted model. `publish ran Nx` is the "
            "tool's own counter after the whole cell; `+M model calls` is the cost of the second resume. "
            "CrewAI and the Claude Agent SDK have no resume API to drive: their cards block inside one "
            "call, so the rows state why rather than a number."
        ),
    )
    for framework, probe in (
        ("pydantic_ai", _pydantic),
        ("langgraph", _langgraph),
        ("openai_agents", _openai),
        ("crewai", _crewai),
        ("claude_agent_sdk", _claude_agent_sdk),
    ):
        import examples.cli_shared.world as world
        import examples.crewai_agent.agent as ca
        import examples.langgraph_agent.agent as la
        import examples.openai_agents_agent.agent as oa
        import examples.pydantic_ai_agent.agent as pa

        module = {
            "pydantic_ai": pa,
            "langgraph": la,
            "openai_agents": oa,
            "crewai": ca,
            "claude_agent_sdk": world,
        }[framework]
        with counting_metrics(module, Counter()):
            table.rows.append([LABELS[framework], *probe()])
    return table


def run() -> list[Table]:
    return [adapter_layer(), framework_layer()]
