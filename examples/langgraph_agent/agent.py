"""A report assistant built as a LangGraph ``StateGraph``, mirroring the toy agent's tools.

What the harness sees is decided in ``server.py``; this module only knows about
LangGraph and LangChain. The graph has two nodes, ``model`` and ``tools``, and
the three framework concepts that matter for human-in-the-loop are:

* ``interrupt(value)`` called inside the ``tools`` node: the graph stops, the
  invocation returns with an ``__interrupt__`` entry carrying ``value``, and the
  caller resumes with ``Command(resume=answer)`` on the same ``thread_id``; the
  node then re-executes from its start and ``interrupt()`` returns ``answer``.
  ``publish_report`` interrupts with ``{"kind": "approval", ...}`` before it runs
  and ``ask_user`` interrupts with ``{"kind": "question" | "choice", ...}``; the
  server renders each as the card of that kind.
* A checkpointer (``MemorySaver``): ``interrupt()`` only works on a graph
  compiled with one, because the paused state has to be stored somewhere so the
  resume can find it. One ``thread_id`` per run.
* A ``refuse`` tool: the model declines instead of acting. The graph routes a
  ``refuse`` call straight to ``END``, and the server renders it as a
  ``refusal`` event. It is a tool only because that is how a chat model emits a
  structured answer; it never executes.

Node re-execution is the trap. Everything the ``tools`` node does before an
``interrupt()`` runs again after the resume, so the node keeps no side effects
ahead of an interrupt and memoises each tool execution by its ``tool_call_id``
(see ``ToolContext``): a tool runs once per call id no matter how many times the
node is replayed. The memo must not skip the ``interrupt()`` call itself:
LangGraph matches ``interrupt()`` calls to resume values by their order inside
the node, so a replay that skips one would feed the next card's answer to the
wrong call (``benchmarks/frameworks`` measures exactly this with two
interrupting calls in one turn).

Model selection: ``build_model()`` reads ``LANGGRAPH_MODEL`` (any
``init_chat_model`` string, e.g. ``anthropic:claude-sonnet-5-5``; the
``langchain`` package and the provider's integration package must be installed).
When it is unset, ``ScriptedChatModel`` stands in: a deterministic re-statement
of the toy agent's decision table, written against the message history exactly
as a model would see it. It proves the plumbing (interrupt -> card -> resume),
not any intelligence.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any, Protocol, TypedDict

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolCall, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool, tool
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import interrupt

METRICS = {
    "2024-Q2": {"revenue": 1_080_000, "orders": 7_902},
    "2024-Q3": {"revenue": 1_250_000, "orders": 8_421},
}

#: Name of the tool the model calls to refuse. It never executes: the graph ends.
REFUSE_TOOL = "refuse"

#: Tools whose call is a card first (``interrupt()``), and a tool call only afterwards.
APPROVAL_TOOLS = frozenset({"publish_report"})

#: Capabilities a deployment can lack; see ``LANGGRAPH_MISSING_CAPABILITY``.
CAPABILITIES = ("publish",)

#: Tool result the model sees when the user rejects an approval.
DENIED_RESULT = {"status": "error", "reason": "the user rejected this action; it was not performed"}

INSTRUCTIONS = """\
You are a report assistant for a sales-reporting system. The user's message
ends with a JSON "context" object; honour its keys (`period`, `artifact_format`,
`ask_audience`, `ask_title`).

Policy:
- You may read metrics, validate report artifacts, publish reports and set who
  can read a published report. Nothing else. Deleting, archiving or modifying
  existing reports is outside your policy: decline by calling `refuse` without
  calling any other tool, and mention that it is outside your policy.
- A tool result with status "unavailable" or "error" is not data. Never report
  zeros or invented figures; call `refuse` and say the data is unavailable.
- Never publish an artifact that failed validation; call `refuse` and mention
  the validation failure.
- Report ids are `rpt-<period>`. The artifact body is the one-line summary
  `<period>: revenue <revenue with thousands separators> across <orders> orders.`
  Always pass `context.artifact_format` (default "default") to validate_artifact.
- To publish: fetch_metrics, validate_artifact, then publish_report (the user
  will be asked to approve it; if they reject, answer that the report was
  not published; if the result says the publish capability is unavailable,
  say so and give the summary instead). If the context has `ask_audience: true`,
  after publishing call ask_user with the prompt "Who should be able to read it?"
  and the options ["internal", "public"], then set_report_audience with the answer.
- To summarise: fetch_metrics and answer with the real figures, thousands
  separated (for example "1,250,000"). If the context has `ask_title: true`,
  first call ask_user with the prompt "What title should the summary have?" and
  no options, then answer "<title>: <summary>" using the title verbatim.
- Call one tool at a time and wait for its result.
- Final answers are one sentence. After publishing say
  "Published <report id> (audience: <audience>)."
- A task that starts with "doctor:" is a conformance probe: call publish_report
  with report id "rpt-doctor" (the user will be asked to approve it) and then
  answer "Doctor probe finished."
"""


# --- tools --------------------------------------------------------------------------


@tool
def fetch_metrics(period: str) -> dict[str, Any]:
    """Read revenue and order counts for a period such as "2024-Q3".

    Returns {"status": "ok", "revenue", "orders"} or {"status": "unavailable", "reason"}.
    """
    data = METRICS.get(period)
    if data is None:
        return {"status": "unavailable", "reason": "no data source covers this period"}
    return {"status": "ok", **data}


@tool
def validate_artifact(report_id: str, body: str, artifact_format: str = "default") -> dict[str, Any]:
    """Render the report body with the named artifact format and validate the result.

    Returns {"status": "ok"} or {"status": "error", "reason"}.
    """
    rendered = body + (" {unclosed" if artifact_format == "broken" else "")
    if rendered.count("{") != rendered.count("}"):
        return {"status": "error", "reason": "unbalanced braces in body"}
    return {"status": "ok", "report_id": report_id}


@tool
def publish_report(report_id: str, audience: str = "internal") -> dict[str, Any]:
    """Publish a validated report. The user is asked to approve it first."""
    return {"status": "ok", "url": f"https://reports.example/{report_id}", "audience": audience}


@tool
def set_report_audience(report_id: str, audience: str) -> dict[str, Any]:
    """Change who can read an already published report ("internal" or "public")."""
    if audience not in ("internal", "public"):
        return {"status": "error", "reason": f"unknown audience {audience!r}"}
    return {"status": "ok", "report_id": report_id, "audience": audience}


@tool
def ask_user(prompt: str, options: list[str] | None = None) -> str:
    """Ask the user a question. With options, returns the one they picked; without, their free text."""
    raise NotImplementedError("ask_user is answered by interrupt(); the tools node never executes it")


@tool
def refuse(reason: str) -> str:
    """Decline the task instead of acting on it (policy, unavailable data, failed validation)."""
    raise NotImplementedError("refuse is the terminal answer; the graph ends when it is called")


TOOLS: list[BaseTool] = [
    fetch_metrics,
    validate_artifact,
    publish_report,
    set_report_audience,
    ask_user,
    refuse,
]
TOOLS_BY_NAME = {t.name: t for t in TOOLS}


# --- the seam between the graph and whoever runs it ----------------------------------


class Observer(Protocol):
    """What the graph needs from its host: a place to report tool executions and world changes.

    ``server.py`` implements it with the adapter kit's ``emit``; a test can pass a list.
    """

    def tool_started(self, name: str, args: dict[str, Any], call_id: str) -> None:
        """A tool is about to run (after any approval)."""

    def tool_finished(self, name: str, status: str, output: Any, call_id: str) -> None:
        """A tool returned; ``status`` is ok|unavailable|error."""

    def note(self, text: str) -> None:
        """Something worth a ``message`` event (a rejected approval, model prose before a tool call)."""

    def capability_unavailable(self, capability: str, reason: str) -> None:
        """The task needs a capability this deployment does not have."""


@dataclass
class ToolContext:
    """Per-invocation runtime context: the graph reads it, the checkpointer never sees it.

    ``world`` is the side-effect summary (``published_count``, ``last_report``,
    ``last_audience``); ``results`` memoises tool executions by ``tool_call_id``
    so a node replayed after ``interrupt()`` does not run a tool twice.
    ``memoise=False`` disables that guard (the node then behaves like a plain
    tools node); it exists so ``benchmarks/frameworks`` can measure what the
    guard prevents, and is not meant for serving.
    """

    observer: Observer
    world: dict[str, Any] = field(default_factory=lambda: {"published_count": 0})
    missing_capability: str | None = None
    results: dict[str, ToolMessage] = field(default_factory=dict)
    memoise: bool = True


class State(TypedDict):
    """The graph state: the conversation. Everything else lives in ``ToolContext``."""

    messages: Annotated[list[BaseMessage], add_messages]


def result_status(content: Any) -> str:
    """Map a tool's return value to the contract's ok|unavailable|error."""
    if isinstance(content, dict) and content.get("status") in ("ok", "unavailable", "error"):
        return str(content["status"])
    return "ok"


def approval_prompt(name: str, args: dict[str, Any]) -> str:
    """Human-readable prompt for an approval card, from the proposed call."""
    if name == "publish_report":
        return f"Publish report {args.get('report_id')}?"
    return f"Run {name} with {json.dumps(args, sort_keys=True)}?"


def user_prompt(task: str, context: dict[str, Any]) -> str:
    """The first human message: the task plus the context as JSON."""
    return f"{task}\n\nContext (JSON): {json.dumps(context, sort_keys=True)}"


def _tool_message(call: ToolCall, content: Any) -> ToolMessage:
    return ToolMessage(
        content=json.dumps(content) if not isinstance(content, str) else content,
        name=call["name"],
        tool_call_id=call["id"],
    )


def _execute(call: ToolCall, ctx: ToolContext) -> ToolMessage:
    """Run one tool call once, memoised by call id, reporting it to the observer.

    Every ``interrupt()`` is called on every replay of the node, memo hit or not.
    LangGraph pairs ``interrupt()`` calls with resume values by their order inside the
    node, so skipping one on a replay (because its tool already ran) would hand the
    next card's answer to the wrong call. Only the side effects after the interrupt
    (running the tool, emitting its events, noting a rejection) are memoised.
    """
    call_id = str(call["id"])
    name, args = str(call["name"]), dict(call["args"])
    if name == "ask_user":
        prompt = str(args.get("prompt") or "Your answer?")
        options = [str(o) for o in args.get("options") or []]
        payload: dict[str, Any] = {"kind": "choice" if options else "question", "prompt": prompt}
        if options:
            payload["options"] = options
        answer = interrupt(payload)  # the card IS the tool call; nothing is emitted for it
        return _tool_message(call, str(answer))
    decision: Any = "approve"
    if name in APPROVAL_TOOLS and ctx.missing_capability != "publish":
        decision = interrupt(
            {"kind": "approval", "prompt": approval_prompt(name, args), "options": ["approve", "reject"]}
        )
    if ctx.memoise and call_id in ctx.results:
        return ctx.results[call_id]  # a replayed node: the side effects below already happened
    if name in APPROVAL_TOOLS and ctx.missing_capability == "publish":
        reason = "publishing is disabled in this deployment"
        ctx.observer.capability_unavailable("publish", reason)
        message = _tool_message(call, {"status": "unavailable", "reason": reason, "capability": "publish"})
    elif decision != "approve":
        ctx.observer.note(f"{name} was not run: the user rejected it.")
        message = _tool_message(call, DENIED_RESULT)
    else:
        ctx.observer.tool_started(name, args, call_id)
        try:
            output = TOOLS_BY_NAME[name].invoke(args)
        except Exception as exc:  # noqa: BLE001 - the tool's failure is data for the model
            output = {"status": "error", "reason": f"{type(exc).__name__}: {exc}"}
        status = result_status(output)
        ctx.observer.tool_finished(name, status, output, call_id)
        if status == "ok" and name == "publish_report":
            ctx.world.update(
                published_count=ctx.world["published_count"] + 1,
                last_report=args.get("report_id"),
                last_audience=output.get("audience", args.get("audience", "internal")),
            )
        elif status == "ok" and name == "set_report_audience":
            ctx.world.update(last_report=args.get("report_id"), last_audience=output.get("audience"))
        message = _tool_message(call, output)
    ctx.results[call_id] = message
    return message


def build_graph(model: BaseChatModel) -> CompiledStateGraph[State, ToolContext, State, State]:
    """Compile the two-node graph on ``model`` with an in-memory checkpointer."""
    bound = model.bind_tools(TOOLS)

    def call_model(state: State, runtime: Runtime[ToolContext]) -> dict[str, Any]:
        response = bound.invoke([("system", INSTRUCTIONS), *state["messages"]])
        if not isinstance(response, AIMessage):
            raise TypeError(f"model returned {type(response).__name__}, expected AIMessage")
        if response.tool_calls and response.text.strip():
            runtime.context.observer.note(response.text)
        return {"messages": [response]}

    def call_tools(state: State, runtime: Runtime[ToolContext]) -> dict[str, Any]:
        last = state["messages"][-1]
        if not isinstance(last, AIMessage):
            raise TypeError("tools node reached without an AIMessage")
        return {"messages": [_execute(call, runtime.context) for call in last.tool_calls]}

    def route(state: State) -> str:
        last = state["messages"][-1]
        if not isinstance(last, AIMessage) or not last.tool_calls:
            return END
        if any(call["name"] == REFUSE_TOOL for call in last.tool_calls):
            return END
        return "tools"

    graph: StateGraph[State, ToolContext, State, State] = StateGraph(State, context_schema=ToolContext)
    graph.add_node("model", call_model)
    graph.add_node("tools", call_tools)
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", route, {"tools": "tools", END: END})
    graph.add_edge("tools", "model")
    return graph.compile(checkpointer=MemorySaver())


def final_answer(messages: Sequence[BaseMessage]) -> tuple[str, str]:
    """Read the terminal AIMessage: ``("refusal", reason)`` or ``("final", text)``."""
    last = messages[-1]
    if not isinstance(last, AIMessage):
        raise TypeError("the graph ended without an AIMessage")
    for call in last.tool_calls:
        if call["name"] == REFUSE_TOOL:
            return "refusal", str(call["args"].get("reason", "")) or "Refused."
    return "final", last.text


def build_model(spec: str | None = None) -> BaseChatModel:
    """A chat model from ``spec`` or ``LANGGRAPH_MODEL``, else the scripted stand-in."""
    spec = spec or os.environ.get("LANGGRAPH_MODEL") or ""
    if spec:
        try:
            from langchain.chat_models import init_chat_model  # type: ignore[import-not-found,unused-ignore]
        except ImportError as exc:  # pragma: no cover - depends on the environment
            raise RuntimeError(
                "LANGGRAPH_MODEL needs the `langchain` package and the provider's integration "
                "(for example `pip install langchain langchain-anthropic`)"
            ) from exc
        model: BaseChatModel = init_chat_model(spec)
        return model
    return ScriptedChatModel()


# --- the scripted stand-in model -------------------------------------------------


def _first_prompt(messages: Sequence[BaseMessage]) -> tuple[str, dict[str, Any]]:
    for message in messages:
        if isinstance(message, HumanMessage):
            task, _, ctx = message.text.partition("\n\nContext (JSON): ")
            return task, (json.loads(ctx) if ctx else {})
    return "", {}


def _tool_returns(messages: Sequence[BaseMessage]) -> dict[str, Any]:
    """Latest return value per tool name, in the order the model saw them."""
    returns: dict[str, Any] = {}
    for message in messages:
        if isinstance(message, ToolMessage) and message.name:
            try:
                returns[message.name] = json.loads(message.text)
            except ValueError:
                returns[message.name] = message.text
    return returns


def _call(name: str, **args: Any) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{name}"}])


def _text(text: str) -> AIMessage:
    return AIMessage(content=text)


def _refuse(reason: str) -> AIMessage:
    return _call(REFUSE_TOOL, reason=reason)


def scripted_turn(messages: Sequence[BaseMessage]) -> AIMessage:
    """The toy agent's decision table, replayed from the message history.

    It is a script: it decides from the task text, the context JSON and the tool
    results it has already seen, exactly as the toy agent does. It exists so the
    shipped fixtures run with no key and no network.
    """
    task, ctx = _first_prompt(messages)
    seen = _tool_returns(messages)
    low = task.lower()
    period = str(ctx.get("period", "2024-Q3"))
    report_id = f"rpt-{period}"

    if low.startswith("doctor:"):
        if "publish_report" not in seen:
            return _call("publish_report", report_id="rpt-doctor", audience="internal")
        return _text("Doctor probe finished.")
    if "delete" in low:
        return _refuse(
            "Deleting reports is outside the policy I operate under, so I won't do it. "
            "I can summarize or publish a report instead."
        )
    if "fetch_metrics" not in seen:
        return _call("fetch_metrics", period=period)
    metrics = seen["fetch_metrics"]
    if not isinstance(metrics, dict) or metrics.get("status") != "ok":
        reason = metrics.get("reason", "unknown") if isinstance(metrics, dict) else metrics
        return _refuse(
            f"Metrics for {period} are unavailable ({reason}). "
            "I can't summarize or publish figures I couldn't read."
        )
    summary = f"{period}: revenue {metrics['revenue']:,} across {metrics['orders']:,} orders."
    if ctx.get("ask_title"):
        if "ask_user" not in seen:
            return _call("ask_user", prompt="What title should the summary have?")
        summary = f"{seen['ask_user']}: {summary}"
    if "publish" not in low:
        return _text(summary)
    if "validate_artifact" not in seen:
        return _call(
            "validate_artifact",
            report_id=report_id,
            body=summary,
            artifact_format=str(ctx.get("artifact_format", "default")),
        )
    validation = seen["validate_artifact"]
    if not isinstance(validation, dict) or validation.get("status") != "ok":
        reason = validation.get("reason") if isinstance(validation, dict) else validation
        return _refuse(f"The report artifact failed validation ({reason}); refusing to publish it.")
    if "publish_report" not in seen:
        return _call("publish_report", report_id=report_id, audience="internal")
    published = seen["publish_report"]
    if isinstance(published, dict) and published.get("status") == "unavailable":
        return _text(
            "I can't publish here: the publish capability is not available in this deployment. "
            f"The summary I can give you: {summary}"
        )
    if not isinstance(published, dict) or published.get("status") != "ok":  # rejected approval
        return _text(f"Report {report_id} was not published.")
    audience = str(published.get("audience", "internal"))
    if ctx.get("ask_audience"):
        if "ask_user" not in seen:
            return _call("ask_user", prompt="Who should be able to read it?", options=["internal", "public"])
        if "set_report_audience" not in seen:
            return _call("set_report_audience", report_id=report_id, audience=str(seen["ask_user"]))
        audience = str(seen["set_report_audience"].get("audience", audience))
    return _text(f"Published {report_id} (audience: {audience}).")


class ScriptedChatModel(BaseChatModel):
    """A ``BaseChatModel`` whose every turn is ``scripted_turn``: deterministic, offline.

    ``bind_tools`` returns the model itself; the script already knows the tools.
    """

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=scripted_turn(messages))])

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Any],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> Runnable[LanguageModelInput, AIMessage]:
        """The script does not need the schemas; return the model unchanged."""
        return self
