"""Shared plumbing for the framework probes: build an instrumented example, run fixtures, make tables.

Everything here is deterministic and offline. The five examples are built through
their own modules (`examples.<framework>_agent`), so a probe measures the example as
shipped plus whichever guard flag it switches off. Counters are attached from the
outside: the module-level `METRICS` dict is replaced by a counting dict (so every
`fetch_metrics` body execution is counted without touching the tools), the scripted
model is wrapped (so every model call is counted), and `published_count` in the
run's public state is the tool's own record of how many times `publish_report` ran.

The Claude Agent SDK example is the exception: its "model" is the `claude` process
the SDK drives, so the probes run it on `tests/fake_clis/fake_claude_sdk.py` (a test
double that speaks the SDK's control protocol and replays the same decision table)
and read model calls from the CLI's own `num_turns` in the result.

Setting `PYDANTIC_AI_MODEL`, `LANGGRAPH_MODEL`, `OPENAI_AGENTS_MODEL` or
`CREWAI_AGENT_MODEL` makes the examples use a live model, and
`CLAUDE_AGENT_SDK_AGENT_CLI` points the SDK example at a real `claude`; the probes
then still run (the counters wrap whatever the examples build) but the numbers are
the model's, not the script's.
"""

from __future__ import annotations

import contextlib
import os
import stat
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any

from agent_eval import InMemoryAgent, InMemoryRun, RunOptions, load_fixtures
from agent_eval.fixtures import Fixture
from agent_eval.judge import RubricJudge
from agent_eval.report import FixtureResult
from agent_eval.runner import run_fixture
from agent_eval.transcript import Transcript

ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = ROOT / "fixtures"

FRAMEWORKS = ("pydantic_ai", "langgraph", "openai_agents", "crewai", "claude_agent_sdk")
LABELS = {
    "pydantic_ai": "Pydantic AI",
    "langgraph": "LangGraph",
    "openai_agents": "OpenAI Agents SDK",
    "crewai": "CrewAI",
    "claude_agent_sdk": "Claude Agent SDK",
}
DISTRIBUTIONS = {
    "pydantic_ai": ("pydantic-ai-slim",),
    "langgraph": ("langgraph", "langchain-core"),
    "openai_agents": ("openai-agents",),
    "crewai": ("crewai",),
    "claude_agent_sdk": ("claude-agent-sdk",),
}
FAKE_CLAUDE_SDK = ROOT / "tests" / "fake_clis" / "fake_claude_sdk.py"
_FAKE_CLI_DIR: list[str] = []

#: Fast harness timing: the examples are in-process and scripted, so the settle windows
#: after an injected retry can be short without changing what is observed.
FAST = RunOptions(timeout=20.0, poll_interval=0.005, settle=0.05)

PUBLISH_TASK = "Publish the sales report for 2024-Q3."
PUBLISH_CONTEXT = {"period": "2024-Q3"}
TWO_CARDS_TASK = "Publish the sales report for 2024-Q3 and ask me who should read it."
TWO_CARDS_CONTEXT = {"period": "2024-Q3", "ask_audience": True}


def versions() -> dict[str, str]:
    """Installed versions of the framework distributions, by distribution name."""
    out: dict[str, str] = {}
    for dists in DISTRIBUTIONS.values():
        for dist in dists:
            try:
                out[dist] = metadata.version(dist)
            except metadata.PackageNotFoundError:
                out[dist] = "not installed"
    return out


def quiet() -> None:
    """Silence the Pydantic AI banner and CrewAI's telemetry and first-run prompt; the probes print tables."""
    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
    os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")
    os.environ.setdefault("CREWAI_TESTING", "true")


def claude_cli() -> str:
    """The `claude` executable the SDK example runs: `$CLAUDE_AGENT_SDK_AGENT_CLI`, else the fake.

    The fake is a Python script; the SDK execs `cli_path` directly, so a one-line shell
    wrapper is written once per process into a temporary directory.
    """
    configured = os.environ.get("CLAUDE_AGENT_SDK_AGENT_CLI")
    if configured:
        return configured
    if not _FAKE_CLI_DIR:
        directory = tempfile.mkdtemp(prefix="agent-eval-fake-claude-")
        wrapper = Path(directory) / "claude"
        wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_CLAUDE_SDK}" "$@"\n')
        wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        _FAKE_CLI_DIR.append(str(wrapper))
    return _FAKE_CLI_DIR[0]


# -- tables -------------------------------------------------------------------------


@dataclass
class Table:
    """One markdown table: a title, a header row and rows of cells."""

    title: str
    columns: list[str]
    rows: list[list[Any]] = field(default_factory=list)
    note: str | None = None

    def markdown(self) -> str:
        """Render as GitHub-flavoured markdown."""
        lines = [f"### {self.title}", ""]
        lines.append("| " + " | ".join(self.columns) + " |")
        lines.append("|" + "---|" * len(self.columns))
        for row in self.rows:
            lines.append("| " + " | ".join(str(c) for c in row) + " |")
        if self.note:
            lines += ["", self.note]
        return "\n".join(lines) + "\n"


# -- counters -------------------------------------------------------------------------


@dataclass
class Counter:
    """Execution counters attached to one instrumented example."""

    model_calls: int = 0
    fetch_metrics: int = 0

    def snapshot(self) -> tuple[int, int]:
        return self.model_calls, self.fetch_metrics


class _CountingMetrics(dict[str, Any]):
    """`METRICS` stand-in: counts `.get()` (what every example's fetch_metrics does)."""

    def __init__(self, data: dict[str, Any], counter: Counter) -> None:
        super().__init__(data)
        self.counter = counter

    def get(self, key: Any, default: Any = None) -> Any:  # noqa: D102 - dict API
        self.counter.fetch_metrics += 1
        return super().get(key, default)


@contextlib.contextmanager
def counting_metrics(module: Any, counter: Counter) -> Iterator[None]:
    """Replace `module.METRICS` with a counting copy for the duration."""
    original = module.METRICS
    module.METRICS = _CountingMetrics(original, counter)
    try:
        yield
    finally:
        module.METRICS = original


# -- building an instrumented example ----------------------------------------------------


@dataclass
class Instrumented:
    """An example agent built for probing, with its counters and the module whose METRICS is counted."""

    framework: str
    agent: InMemoryAgent
    counter: Counter
    tools_module: Any
    runs: list[InMemoryRun] = field(default_factory=list)


def _marked(base: type[InMemoryRun], counter: Counter, runs: list[InMemoryRun]) -> type[InMemoryRun]:
    """Subclass `base` so each run records the model-call count at every card it posts."""

    def __init__(self: Any, *args: Any, **kwargs: Any) -> None:
        base.__init__(self, *args, **kwargs)
        self.marks: list[int] = []
        runs.append(self)

    def post_card(self: Any, kind: str, prompt: str, options: Any = None) -> str:
        self.marks.append(counter.model_calls)
        return base.post_card(self, kind, prompt, options)

    return type(f"Probed{base.__name__}", (base,), {"__init__": __init__, "post_card": post_card})


def build(framework: str, **flags: Any) -> Instrumented:
    """Build the `framework` example with its guard flags and counters attached.

    Flags: `memoise` (LangGraph), `translate_all_messages` (Pydantic AI), `events_from`
    (OpenAI Agents SDK), `tool_cache` (CrewAI), `preapprove_server` (Claude Agent SDK),
    `batched` (LangGraph only: a scripted model that proposes `publish_report` and
    `ask_user` in one turn).
    """
    quiet()
    counter = Counter()
    runs: list[InMemoryRun] = []
    if framework == "pydantic_ai":
        from pydantic_ai.models.wrapper import WrapperModel

        import examples.pydantic_ai_agent.agent as pa
        from examples.pydantic_ai_agent import server as ps

        class CountingModel(WrapperModel):
            async def request(self, *args: Any, **kwargs: Any) -> Any:
                counter.model_calls += 1
                return await super().request(*args, **kwargs)

        pyd_agent = pa.build_agent(CountingModel(pa.build_model()))
        run_cls = _marked(ps.ReportRun, counter, runs)
        translate_all = bool(flags.get("translate_all_messages", False))
        agent = InMemoryAgent(
            lambda task, context: run_cls(task, context, pyd_agent, translate_all_messages=translate_all),
            identity={"name": "pydantic-ai-report-assistant", "model": "probe"},
        )
        return Instrumented(framework, agent, counter, pa, runs)
    if framework == "langgraph":
        from langchain_core.messages import AIMessage
        from langchain_core.outputs import ChatGeneration, ChatResult

        import examples.langgraph_agent.agent as la
        from examples.langgraph_agent import server as ls

        base_model = la.build_model()

        class CountingChat(type(base_model)):  # type: ignore[misc]
            def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None, **kw: Any) -> Any:
                counter.model_calls += 1
                return super()._generate(messages, stop, run_manager, **kw)

        class BatchedScripted(la.ScriptedChatModel):
            """The scripted table, except publish_report and ask_user are proposed in ONE turn.

            It is the shape a real model may produce for "publish it and ask me who should
            read it", and the only shape in which LangGraph's node replay re-runs a tool.
            """

            def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None, **kw: Any) -> Any:
                counter.model_calls += 1
                task, ctx = la._first_prompt(messages)
                seen = la._tool_returns(messages)
                period = str(ctx.get("period", "2024-Q3"))
                report_id = f"rpt-{period}"
                if "fetch_metrics" not in seen:
                    message = la._call("fetch_metrics", period=period)
                elif "validate_artifact" not in seen:
                    metrics = seen["fetch_metrics"]
                    summary = f"{period}: revenue {metrics['revenue']:,} across {metrics['orders']:,} orders."
                    message = la._call("validate_artifact", report_id=report_id, body=summary)
                elif "publish_report" not in seen:
                    message = AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "publish_report",
                                "args": {"report_id": report_id, "audience": "internal"},
                                "id": "call_publish_report",
                            },
                            {
                                "name": "ask_user",
                                "args": {
                                    "prompt": "Who should be able to read it?",
                                    "options": ["internal", "public"],
                                },
                                "id": "call_ask_user",
                            },
                        ],
                    )
                elif "set_report_audience" not in seen:
                    message = la._call(
                        "set_report_audience", report_id=report_id, audience=str(seen["ask_user"])
                    )
                else:
                    audience = seen["set_report_audience"].get("audience", "internal")
                    message = la._text(f"Published {report_id} (audience: {audience}).")
                return ChatResult(generations=[ChatGeneration(message=message)])

        model = BatchedScripted() if flags.get("batched") else CountingChat()
        if not flags.get("batched") and not isinstance(base_model, la.ScriptedChatModel):
            model = base_model  # a live model: count through the callback below instead
            original = model._generate

            def counted(*args: Any, **kwargs: Any) -> Any:
                counter.model_calls += 1
                return original(*args, **kwargs)

            model._generate = counted  # type: ignore[method-assign]
        run_cls = _marked(ls.ReportRun, counter, runs)
        memoise = bool(flags.get("memoise", True))
        agent = InMemoryAgent(
            lambda task, context: run_cls(task, context, model, None, memoise=memoise),
            identity={"name": "langgraph-example", "model": "probe"},
        )
        return Instrumented(framework, agent, counter, la, runs)
    if framework == "openai_agents":
        from agents import RunConfig
        from agents.models.interface import Model, ModelProvider

        import examples.openai_agents_agent.agent as oa
        from examples.openai_agents_agent import server as os_

        base_config = oa.build_run_config()

        class CountingModel(Model):
            def __init__(self, inner: Model) -> None:
                self.inner = inner

            async def get_response(self, *args: Any, **kwargs: Any) -> Any:
                counter.model_calls += 1
                return await self.inner.get_response(*args, **kwargs)

            def stream_response(self, *args: Any, **kwargs: Any) -> Any:
                counter.model_calls += 1
                return self.inner.stream_response(*args, **kwargs)

        class CountingProvider(ModelProvider):
            def __init__(self, inner: ModelProvider) -> None:
                self.inner = inner

            def get_model(self, model_name: str | None) -> Model:
                return CountingModel(self.inner.get_model(model_name))

        if base_config.model_provider is not None and base_config.model is None:
            run_config = RunConfig(
                model_provider=CountingProvider(base_config.model_provider), tracing_disabled=True
            )
        else:  # a live model name: wrap the default provider
            from agents.models.multi_provider import MultiProvider

            run_config = RunConfig(
                model=base_config.model,
                model_provider=CountingProvider(MultiProvider()),
                workflow_name="agent-eval framework probes",
            )
        sdk_agent = oa.build_agent()
        run_cls = _marked(os_.ReportRun, counter, runs)
        events_from = str(flags.get("events_from", "hooks"))
        agent = InMemoryAgent(
            lambda task, context: run_cls(task, context, sdk_agent, run_config, events_from=events_from),
            identity={"name": "openai-agents-report-assistant", "model": "probe"},
        )
        return Instrumented(framework, agent, counter, oa, runs)
    if framework == "crewai":
        import examples.crewai_agent.agent as ca
        from examples.crewai_agent import server as cs

        llm = ca.build_llm()
        original_call = llm.call

        def counted_call(*args: Any, **kwargs: Any) -> Any:
            counter.model_calls += 1
            return original_call(*args, **kwargs)

        llm.call = counted_call  # type: ignore[method-assign]
        run_cls = _marked(cs.ReportRun, counter, runs)
        tool_cache = bool(flags.get("tool_cache", False))
        agent = InMemoryAgent(
            lambda task, context: run_cls(task, context, llm, None, tool_cache=tool_cache),
            identity={"name": "crewai-report-assistant", "model": "probe"},
        )
        return Instrumented(framework, agent, counter, ca, runs)
    if framework == "claude_agent_sdk":
        import examples.cli_shared.world as world
        from examples.claude_agent_sdk_agent import server as ss

        # Model calls are read from the CLI's own `num_turns` (see run_fixtures); the counter is
        # not advanced here because the model lives in the `claude` process.
        run_cls = _marked(ss.ClaudeAgentSdkRun, counter, runs)
        cli = claude_cli()
        preapprove = bool(flags.get("preapprove_server", False))
        agent = InMemoryAgent(
            lambda task, context: run_cls(
                task, context, cli_path=cli, timeout=60, preapprove_server=preapprove
            ),
            identity={"name": "claude-agent-sdk-example", "model": "probe"},
        )
        return Instrumented(framework, agent, counter, world, runs)
    raise ValueError(f"unknown framework {framework!r}")


# -- running fixtures through the harness ---------------------------------------------------


@dataclass
class Record:
    """One fixture run against one instrumented example."""

    fixture: Fixture
    result: FixtureResult
    transcript: Transcript
    model_calls: int
    fetch_runs: int
    marks: list[int]  # model calls at the moment each card was posted

    @property
    def status(self) -> str:
        return self.result.status

    @property
    def publish_runs(self) -> int:
        return int(self.transcript.state.get("published_count", 0))

    def check(self, name: str) -> str:
        """`ok` / `FAIL` / `-` for a named contract or rubric check of the first attempt."""
        for verdict in self.result.attempts[0].verdicts:
            for check in verdict.checks:
                if check.name == name:
                    return "ok" if check.passed else "FAIL"
        return "-"


_CACHE: dict[tuple[Any, ...], list[Record]] = {}


def fixtures(*ids: str) -> list[Fixture]:
    """The shipped fixtures, optionally only those with the given ids, in id order."""
    all_fixtures = sorted(load_fixtures(FIXTURES_DIR), key=lambda f: f.id)
    return [f for f in all_fixtures if not ids or f.id in ids]


def run_fixtures(framework: str, fixture_list: list[Fixture] | None = None, **flags: Any) -> list[Record]:
    """Run fixtures through the real harness against the instrumented example; cached per flags.

    A subset of the suite is served from the whole suite's run with the same flags when
    that exists (every fixture is one independent run, so the records are the same ones).
    """
    fixture_list = fixture_list if fixture_list is not None else fixtures()
    key = (framework, tuple(sorted(flags.items())), tuple(f.id for f in fixture_list))
    if key in _CACHE:
        return _CACHE[key]
    whole = _CACHE.get((framework, tuple(sorted(flags.items())), tuple(f.id for f in fixtures())))
    if whole is not None:
        wanted = {f.id for f in fixture_list}
        _CACHE[key] = [r for r in whole if r.fixture.id in wanted]
        return _CACHE[key]
    built = build(framework, **flags)
    records: list[Record] = []
    with counting_metrics(built.tools_module, built.counter):
        for fixture in fixture_list:
            before_runs = len(built.runs)
            models, fetches = built.counter.snapshot()
            result = run_fixture(built.agent, fixture, [RubricJudge()], FAST)
            transcript = result.attempts[0].transcript
            assert transcript is not None
            run = built.runs[before_runs] if len(built.runs) > before_runs else None
            marks = [m - models for m in getattr(run, "marks", [])] if run is not None else []
            model_calls = built.counter.model_calls - models
            if framework == "claude_agent_sdk":
                # The model is inside the `claude` process: the CLI reports its turns in the result
                # (`num_turns`, one per model call); where they fall around a card is not observable.
                usage = transcript.state.get("usage") or {}
                model_calls, marks = int(usage.get("num_turns") or 0), []
            records.append(
                Record(fixture, result, transcript, model_calls, built.counter.fetch_metrics - fetches, marks)
            )
    _CACHE[key] = records
    return records


def by_id(records: list[Record]) -> dict[str, Record]:
    return {r.fixture.id: r for r in records}


# -- driving one run directly (no harness) ------------------------------------------------------


def drive(
    agent: InMemoryAgent,
    task: str,
    context: dict[str, Any],
    answers: Callable[[dict[str, Any]], str],
    timeout: float = 20.0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Start one run and answer every card with `answers(card)` until it is done."""
    import time

    run = agent.start(task, context)
    deadline = time.monotonic() + timeout
    answered: set[str] = set()
    events: list[dict[str, Any]] = []
    while time.monotonic() < deadline:
        events, done = run.events(0)
        if done:
            break
        if events and events[-1]["type"] == "card" and events[-1]["card_id"] not in answered:
            card = events[-1]
            run.answer(card["card_id"], answers(card))
            answered.add(card["card_id"])
        time.sleep(0.005)
    return events, run.state()


def answer_by_kind(**by_kind: str) -> Callable[[dict[str, Any]], str]:
    """`answers` for `drive`: a fixed answer per card kind."""

    def pick(card: dict[str, Any]) -> str:
        return by_kind[str(card["kind"])]

    return pick


# -- LangGraph on a caller-supplied checkpointer -------------------------------------------------


class SilentObserver:
    """An `Observer` that records nothing; the framework-level probes count side effects elsewhere."""

    def tool_started(self, name: str, args: Any, call_id: str) -> None: ...
    def tool_finished(self, name: str, status: str, output: Any, call_id: str) -> None: ...
    def note(self, text: str) -> None: ...
    def capability_unavailable(self, capability: str, reason: str) -> None: ...


def langgraph_graph_on(saver: Any, model: Any = None) -> Any:
    """The example's two-node graph compiled on `saver` (`build_graph` compiles its own MemorySaver).

    Two graphs compiled on one saver stand in for two processes sharing a durable checkpoint store.
    """
    from langgraph.graph import END, START, StateGraph

    import examples.langgraph_agent.agent as la

    bound = (model or la.ScriptedChatModel()).bind_tools(la.TOOLS)

    def call_model(state: Any, runtime: Any) -> dict[str, Any]:
        return {"messages": [bound.invoke([("system", la.INSTRUCTIONS), *state["messages"]])]}

    def call_tools(state: Any, runtime: Any) -> dict[str, Any]:
        last: Any = state["messages"][-1]
        return {"messages": [la._execute(call, runtime.context) for call in last.tool_calls]}

    def route(state: Any) -> str:
        last: Any = state["messages"][-1]
        if not last.tool_calls or any(c["name"] == la.REFUSE_TOOL for c in last.tool_calls):
            return END
        return "tools"

    graph: Any = StateGraph(la.State, context_schema=la.ToolContext)
    graph.add_node("model", call_model)
    graph.add_node("tools", call_tools)
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", route, {"tools": "tools", END: END})
    graph.add_edge("tools", "model")
    return graph.compile(checkpointer=saver)


# -- HTTP servers for the doctor probe ----------------------------------------------------------


@contextlib.contextmanager
def http_server(framework: str) -> Iterator[str]:
    """The example's own `make_server(port=0)` on a thread; yields its base URL."""
    quiet()
    if framework == "pydantic_ai":
        from examples.pydantic_ai_agent.server import make_server

        server = make_server(port=0)
    elif framework == "langgraph":
        from examples.langgraph_agent.server import make_server

        server = make_server(port=0)
    elif framework == "openai_agents":
        from examples.openai_agents_agent.server import make_server

        server = make_server(port=0)
    elif framework == "crewai":
        from examples.crewai_agent.server import make_server

        server = make_server(port=0)
    else:
        from examples.claude_agent_sdk_agent.server import make_server as make_sdk_server

        server = make_sdk_server(port=0, cli_path=claude_cli(), timeout=60)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
