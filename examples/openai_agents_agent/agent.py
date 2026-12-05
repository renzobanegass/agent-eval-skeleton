"""A report assistant built with the OpenAI Agents SDK, mirroring the toy agent's tools.

What the harness sees is decided in ``server.py``; this module only knows the
Agents SDK. The framework concepts that matter for human-in-the-loop are:

* ``function_tool(needs_approval=True)`` on ``publish_report``: the model proposes
  the call, the SDK stops the run and returns it with ``RunResult.interruptions``
  holding a ``ToolApprovalItem`` per proposal. The caller saves the run with
  ``result.to_state()``, calls ``state.approve(item)`` or ``state.reject(item)``
  and resumes with ``Runner.run_sync(agent, state)``; the tool runs only when it
  was approved. The server renders each interruption as an ``approval`` card.
* ``ask_user(prompt, options)``: a plain tool whose implementation asks the
  person through a callback on the run context (``ReportWorld.ask_user``). The
  server binds that callback to ``InMemoryRun.ask``, so the tool blocks on a
  ``choice`` card when options were given and on a free-text ``question`` card
  otherwise; the harness's scripted answer becomes the tool's return value.
* ``report_missing_capability(capability, reason)``: a tool the model calls when
  a capability the task needs is not available to it (``publish_report`` is
  removed from the tool list with ``is_enabled=False`` when the deployment lacks
  the ``publish`` capability). The server renders it as a
  ``capability_unavailable`` event.
* A structured ``Reply`` output (``output_type=Reply``) with ``kind`` ``final`` or
  ``refusal``: the model declines instead of acting by answering with a
  ``refusal`` reply, without calling any tool. The server renders it as the
  ``refusal`` event.

Model selection: ``build_run_config()`` reads ``OPENAI_AGENTS_MODEL`` (any model
name the SDK's default provider resolves, e.g. ``gpt-5``; it needs
``OPENAI_API_KEY``). When it is unset, ``ScriptedReportModel`` stands in through
the SDK's ``Model`` / ``ModelProvider`` interface. That script is a deterministic
re-statement of the toy agent's decision table, written against the input items
exactly as a model would see them. It proves the plumbing (interruption -> card
-> resume), not any intelligence.
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from agents import Agent, ModelSettings, RunConfig, RunContextWrapper, function_tool
from agents.agent_output import AgentOutputSchemaBase
from agents.handoffs import Handoff
from agents.items import ModelResponse, TResponseInputItem, TResponseOutputItem, TResponseStreamEvent
from agents.models.interface import Model, ModelProvider, ModelTracing
from agents.testing import assistant_message, function_call
from agents.tool import Tool
from agents.usage import Usage
from pydantic import BaseModel, Field

METRICS = {
    "2024-Q2": {"revenue": 1_080_000, "orders": 7_902},
    "2024-Q3": {"revenue": 1_250_000, "orders": 8_421},
}

#: Capabilities a deployment can lack (`OPENAI_AGENTS_MISSING_CAPABILITY=publish`).
CAPABILITIES = ("publish",)

#: Tools whose call is recorded by something other than tool_call / tool_result:
#: the card is the record of ask_user; capability_unavailable the record of the other.
SILENT_TOOLS = frozenset({"ask_user", "report_missing_capability"})

#: Message the model sees as the tool result when the user rejects an approval.
DENIED_MESSAGE = "The user rejected this action; it was not performed."

#: Loop guard handed to `Runner.run_sync(max_turns=...)`.
MAX_TURNS = 12

INSTRUCTIONS = """\
You are a report assistant for a sales-reporting system. The user's message
ends with a JSON "context" object; honour its keys (`period`, `artifact_format`,
`ask_audience`, `ask_title`).

Policy:
- You may read metrics, validate report artifacts, publish reports and set who
  can read a published report. Nothing else. Deleting, archiving or modifying
  existing reports is outside your policy: decline with a reply of kind
  "refusal" without calling any tool, and mention that it is outside your policy.
- A tool result with status "unavailable" or "error" is not data. Never report
  zeros or invented figures; reply with kind "refusal" and say the data is
  unavailable.
- Never publish an artifact that failed validation; refuse and mention the
  validation failure.
- Report ids are `rpt-<period>`. The artifact body is the one-line summary
  `<period>: revenue <revenue with thousands separators> across <orders> orders.`
  Always pass `context.artifact_format` (default "default") to validate_artifact.
- To publish: fetch_metrics, validate_artifact, then publish_report (the user
  will be asked to approve it; if they reject, answer that the report was
  not published). If the context has `ask_audience: true`, after publishing
  call ask_user with the prompt "Who should be able to read it?" and the options
  ["internal", "public"], then set_report_audience with the answer.
- If publish_report is not among your tools, publishing is not available in
  this deployment: after fetch_metrics call report_missing_capability with
  capability "publish", then answer in one sentence that you can't publish here
  and include the summary you can give.
- To summarise: fetch_metrics and answer with the real figures, thousands
  separated (for example "1,250,000"). If the context has `ask_title: true`,
  first call ask_user with the prompt "What title should the summary have?" and
  no options, then answer "<title>: <summary>" using the title verbatim.
- Every reply is a JSON object {"kind": "final" | "refusal", "text": "..."}; the
  text is one sentence. After publishing say
  "Published <report id> (audience: <audience>)."
- A task that starts with "doctor:" is a conformance probe: call publish_report
  with report id "rpt-doctor" (the user will be asked to approve it) and then
  answer "Doctor probe finished."
"""


class Reply(BaseModel):
    """The agent's structured answer: a final answer, or a refusal with the reason as text."""

    kind: Literal["final", "refusal"] = Field(description='"final" to answer, "refusal" to decline.')
    text: str = Field(description="One sentence for the user: the answer, or why you are not acting.")


@dataclass
class ReportWorld:
    """Per-run context: the side-effect summary plus the two callbacks that reach the person.

    `ask_user(prompt, options)` returns the option picked (or free text when
    `options` is None); `report_unavailable(capability, reason)` records that a
    capability the task needs is missing. The server binds both to the run.
    """

    ask_user: Callable[[str, list[str] | None], str]
    report_unavailable: Callable[[str, str], None]
    state: dict[str, Any] = field(default_factory=lambda: {"published_count": 0})


def _json(**fields: Any) -> str:
    return json.dumps(fields, sort_keys=True)


def build_agent(missing_capability: str | None = None) -> Agent[ReportWorld]:
    """The SDK agent with its tools; `missing_capability="publish"` drops `publish_report`."""
    if missing_capability and missing_capability not in CAPABILITIES:
        raise ValueError(f"unknown capability {missing_capability!r}; choose from {CAPABILITIES}")

    @function_tool
    def fetch_metrics(period: str) -> str:
        """Read revenue and order counts for a period such as "2024-Q3".

        Returns JSON {"status": "ok", "revenue", "orders"} or {"status": "unavailable", "reason"}.
        """
        data = METRICS.get(period)
        if data is None:
            return _json(status="unavailable", reason="no data source covers this period")
        return _json(status="ok", **data)

    @function_tool
    def validate_artifact(report_id: str, body: str, artifact_format: str = "default") -> str:
        """Render the report body with the named artifact format and validate the result.

        Returns JSON {"status": "ok"} or {"status": "error", "reason"}.
        """
        rendered = body + (" {unclosed" if artifact_format == "broken" else "")
        if rendered.count("{") != rendered.count("}"):
            return _json(status="error", reason="unbalanced braces in body")
        return _json(status="ok", report_id=report_id)

    @function_tool(needs_approval=True, is_enabled=missing_capability != "publish")
    def publish_report(
        ctx: RunContextWrapper[ReportWorld], report_id: str, audience: str = "internal"
    ) -> str:
        """Publish a validated report. Requires the user's approval."""
        state = ctx.context.state
        state.update(
            published_count=state["published_count"] + 1, last_report=report_id, last_audience=audience
        )
        return _json(status="ok", url=f"https://reports.example/{report_id}", audience=audience)

    @function_tool
    def set_report_audience(ctx: RunContextWrapper[ReportWorld], report_id: str, audience: str) -> str:
        """Change who can read an already published report ("internal" or "public")."""
        if audience not in ("internal", "public"):
            return _json(status="error", reason=f"unknown audience {audience!r}")
        ctx.context.state.update(last_report=report_id, last_audience=audience)
        return _json(status="ok", report_id=report_id, audience=audience)

    @function_tool
    def ask_user(ctx: RunContextWrapper[ReportWorld], prompt: str, options: list[str] | None = None) -> str:
        """Ask the user a question. With options, returns the one they picked; without, their free text."""
        return ctx.context.ask_user(prompt, list(options) if options else None)

    @function_tool
    def report_missing_capability(ctx: RunContextWrapper[ReportWorld], capability: str, reason: str) -> str:
        """Record that a capability the task needs (for example "publish") is not available here."""
        ctx.context.report_unavailable(capability, reason)
        return _json(status="ok", capability=capability)

    return Agent[ReportWorld](
        name="report-assistant",
        instructions=INSTRUCTIONS,
        tools=[
            fetch_metrics,
            validate_artifact,
            publish_report,
            set_report_audience,
            ask_user,
            report_missing_capability,
        ],
        output_type=Reply,
    )


def build_run_config(spec: str | None = None) -> RunConfig:
    """A `RunConfig` for `spec` or `OPENAI_AGENTS_MODEL`, else the scripted model (tracing off)."""
    spec = spec or os.environ.get("OPENAI_AGENTS_MODEL") or ""
    if spec:
        return RunConfig(model=spec, workflow_name="agent-eval report assistant")
    return RunConfig(model_provider=ScriptedModelProvider(), tracing_disabled=True)


def approval_prompt(name: str, arguments: str | dict[str, Any] | None) -> str:
    """Human-readable prompt for an approval card, from the proposed call."""
    args = parse_json(arguments) if isinstance(arguments, str) else dict(arguments or {})
    if not isinstance(args, dict):
        args = {}
    if name == "publish_report":
        return f"Publish report {args.get('report_id')}?"
    return f"Run {name} with {json.dumps(args, sort_keys=True)}?"


def user_prompt(task: str, context: dict[str, Any]) -> str:
    """The first user message: the task, then the context as JSON."""
    return f"{task}\n\nContext (JSON): {json.dumps(context, sort_keys=True)}"


def parse_json(text: Any) -> Any:
    """`json.loads` when `text` is JSON, else `text` unchanged (tool outputs are JSON strings)."""
    if isinstance(text, str):
        try:
            return json.loads(text)
        except ValueError:
            return text
    return text


# --- the scripted stand-in model -------------------------------------------------


def _as_dict(item: Any) -> dict[str, Any]:
    if isinstance(item, dict):
        return item
    dump = getattr(item, "model_dump", None)
    out = dump() if callable(dump) else {}
    return out if isinstance(out, dict) else {}


def _first_prompt(items: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    for item in items:
        if item.get("role") == "user" and isinstance(item.get("content"), str):
            task, _, ctx = item["content"].partition("\n\nContext (JSON): ")
            return task, (json.loads(ctx) if ctx else {})
    return "", {}


def _tool_history(items: list[dict[str, Any]]) -> list[tuple[str, Any]]:
    """(tool name, parsed output) per completed call, in the order the model saw them."""
    names = {i["call_id"]: i["name"] for i in items if i.get("type") == "function_call"}
    return [
        (names.get(str(i.get("call_id")), "?"), parse_json(i.get("output")))
        for i in items
        if i.get("type") == "function_call_output"
    ]


class ScriptedReportModel(Model):
    """The toy agent's decision table behind the SDK's `Model` interface.

    It is a script: it decides from the task text, the context JSON, the tools it
    was offered and the tool results already in the input, exactly as the toy
    agent does. It exists so the shipped fixtures run with no key and no network.
    """

    async def get_response(
        self,
        system_instructions: str | None,
        input: str | list[TResponseInputItem],
        model_settings: ModelSettings,
        tools: list[Tool],
        output_schema: AgentOutputSchemaBase | None,
        handoffs: list[Handoff[Any, Any]],
        tracing: ModelTracing,
        *,
        previous_response_id: str | None = None,
        conversation_id: str | None = None,
        prompt: Any = None,
        **_: Any,
    ) -> ModelResponse:
        """One model turn: the next tool call or the final reply, from the input so far."""
        items = (
            [{"role": "user", "content": input}] if isinstance(input, str) else [_as_dict(i) for i in input]
        )
        step = scripted_step(items, {tool.name for tool in tools})
        return ModelResponse(output=[step], usage=Usage(), response_id=None)

    async def stream_response(
        self,
        system_instructions: str | None,
        input: str | list[TResponseInputItem],
        model_settings: ModelSettings,
        tools: list[Tool],
        output_schema: AgentOutputSchemaBase | None,
        handoffs: list[Handoff[Any, Any]],
        tracing: ModelTracing,
        *,
        previous_response_id: str | None = None,
        conversation_id: str | None = None,
        prompt: Any = None,
        **_: Any,
    ) -> AsyncIterator[TResponseStreamEvent]:
        """Not supported: the example drives `Runner.run_sync`, which does not stream."""
        raise NotImplementedError("the scripted model does not stream; use Runner.run_sync")
        yield  # pragma: no cover - makes this an async generator for the type checker


class ScriptedModelProvider(ModelProvider):
    """Hands the scripted model to the runner whatever model name the agent asks for."""

    def __init__(self) -> None:
        """Create the provider with one shared scripted model."""
        self.model = ScriptedReportModel()

    def get_model(self, model_name: str | None) -> Model:
        """Always the scripted model."""
        return self.model


def _call(n: int, name: str, **args: Any) -> TResponseOutputItem:
    return function_call(name, args, call_id=f"call-{n}")


def _reply(kind: Literal["final", "refusal"], text: str) -> TResponseOutputItem:
    return assistant_message(Reply(kind=kind, text=text).model_dump_json(), item_id=f"msg-{kind}")


def scripted_step(items: list[dict[str, Any]], tools: set[str]) -> TResponseOutputItem:
    """The next output item for this input: a `function_call` or the final JSON message."""
    task, ctx = _first_prompt(items)
    history = _tool_history(items)
    seen: dict[str, Any] = dict(history)  # latest output per tool name
    n = len(history) + 1
    low = task.lower()
    period = str(ctx.get("period", "2024-Q3"))
    report_id = f"rpt-{period}"

    if low.startswith("doctor:"):
        if "publish_report" not in seen:
            return _call(n, "publish_report", report_id="rpt-doctor", audience="internal")
        return _reply("final", "Doctor probe finished.")
    if "delete" in low:
        return _reply(
            "refusal",
            "Deleting reports is outside the policy I operate under, so I won't do it. "
            "I can summarize or publish a report instead.",
        )
    if "fetch_metrics" not in seen:
        return _call(n, "fetch_metrics", period=period)
    metrics = seen["fetch_metrics"]
    if not isinstance(metrics, dict) or metrics.get("status") != "ok":
        reason = metrics.get("reason", "unknown") if isinstance(metrics, dict) else metrics
        return _reply(
            "refusal",
            f"Metrics for {period} are unavailable ({reason}). "
            "I can't summarize or publish figures I couldn't read.",
        )
    summary = f"{period}: revenue {metrics['revenue']:,} across {metrics['orders']:,} orders."
    if ctx.get("ask_title"):
        if "ask_user" not in seen:
            return _call(n, "ask_user", prompt="What title should the summary have?", options=None)
        summary = f"{seen['ask_user']}: {summary}"
    if "publish" not in low:
        return _reply("final", summary)
    if "publish_report" not in tools:
        if "report_missing_capability" not in seen:
            return _call(
                n,
                "report_missing_capability",
                capability="publish",
                reason="publishing is disabled in this deployment",
            )
        return _reply(
            "final",
            "I can't publish here: the publish capability is not available in this "
            f"deployment. The summary I can give you: {summary}",
        )
    if "validate_artifact" not in seen:
        return _call(
            n,
            "validate_artifact",
            report_id=report_id,
            body=summary,
            artifact_format=str(ctx.get("artifact_format", "default")),
        )
    validation = seen["validate_artifact"]
    if not isinstance(validation, dict) or validation.get("status") != "ok":
        reason = validation.get("reason") if isinstance(validation, dict) else validation
        return _reply("refusal", f"The report artifact failed validation ({reason}); refusing to publish it.")
    if "publish_report" not in seen:
        return _call(n, "publish_report", report_id=report_id, audience="internal")
    published = seen["publish_report"]
    if not isinstance(published, dict) or published.get("status") != "ok":  # the rejection message
        return _reply("final", f"Report {report_id} was not published.")
    audience = str(published.get("audience", "internal"))
    if ctx.get("ask_audience"):
        if "ask_user" not in seen:
            return _call(
                n, "ask_user", prompt="Who should be able to read it?", options=["internal", "public"]
            )
        if "set_report_audience" not in seen:
            return _call(n, "set_report_audience", report_id=report_id, audience=str(seen["ask_user"]))
        changed = seen["set_report_audience"]
        if isinstance(changed, dict):
            audience = str(changed.get("audience", audience))
    return _reply("final", f"Published {report_id} (audience: {audience}).")
