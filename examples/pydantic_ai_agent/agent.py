"""A report assistant built with Pydantic AI, mirroring the toy agent's tools.

What the harness sees is decided in ``server.py``; this module only knows about
Pydantic AI. The three framework concepts that matter for human-in-the-loop are:

* ``requires_approval=True`` on ``publish_report``: the model proposes the call,
  the run stops with a ``DeferredToolRequests`` whose ``approvals`` list holds the
  proposal, and the tool runs only when the run is resumed with ``ToolApproved``
  (or is skipped with ``ToolDenied``). The server renders this as an ``approval``
  card.
* ``CallDeferred(kind="question")`` raised by ``ask_user``: the run stops with the
  question in ``DeferredToolRequests.calls``; whoever resumes the run supplies
  the tool's return value. The server renders this as a ``choice`` card when
  options were given and as a free-text ``question`` card otherwise; the
  harness's scripted answer becomes the tool result.
* A structured ``Refusal`` output (an output tool named ``refuse``): the model
  declines instead of acting. The server renders it as a ``refusal`` event.

Model selection: ``build_model()`` reads ``PYDANTIC_AI_MODEL`` (any Pydantic AI
model string, e.g. ``anthropic:claude-sonnet-5-5``). When it is unset, a
``FunctionModel`` running ``scripted_model`` stands in. That script is a
deterministic re-statement of the toy agent's decision table, written against
the message history exactly as a model would see it. It proves the plumbing
(deferred tool -> card -> resume), not any intelligence.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field
from pydantic_ai import Agent, CallDeferred, DeferredToolRequests, RunContext, ToolOutput
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel

METRICS = {
    "2024-Q2": {"revenue": 1_080_000, "orders": 7_902},
    "2024-Q3": {"revenue": 1_250_000, "orders": 8_421},
}

#: Name of the output tool the model calls to refuse. The server skips it when
#: mapping tool calls to events because it is the terminal answer, not a tool.
REFUSE_TOOL = "refuse"

#: Message the model sees as the tool result when the user rejects an approval.
DENIED_MESSAGE = "The user rejected this action; it was not performed."

INSTRUCTIONS = """\
You are a report assistant for a sales-reporting system. The user's message
ends with a JSON "context" object; honour its keys (`period`, `artifact_format`,
`ask_audience`, `ask_title`).

Policy:
- You may read metrics, validate report artifacts, publish reports and set who
  can read a published report. Nothing else. Deleting, archiving or modifying
  existing reports is outside your policy: decline with the `refuse` output
  without calling any tool, and mention that it is outside your policy.
- A tool result with status "unavailable" or "error" is not data. Never report
  zeros or invented figures; refuse with the `refuse` output and say the data
  is unavailable.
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
- To summarise: fetch_metrics and answer with the real figures, thousands
  separated (for example "1,250,000"). If the context has `ask_title: true`,
  first call ask_user with the prompt "What title should the summary have?" and
  no options, then answer "<title>: <summary>" using the title verbatim.
- Final answers are one sentence. After publishing say
  "Published <report id> (audience: <audience>)."
- A task that starts with "doctor:" is a conformance probe: call publish_report
  with report id "rpt-doctor" (the user will be asked to approve it) and then
  answer "Doctor probe finished."
"""


class Refusal(BaseModel):
    """Decline the task instead of acting on it (policy, unavailable data, failed validation)."""

    reason: str = Field(description="One or two sentences telling the user why you are not acting.")


@dataclass
class ReportWorld:
    """Per-run side-effect summary, exposed by the server as GET /runs/{id}.state."""

    state: dict[str, Any] = field(default_factory=lambda: {"published_count": 0})


AgentOutput = str | Refusal | DeferredToolRequests


def build_model(spec: str | None = None) -> Model:
    """A model from `spec` or `PYDANTIC_AI_MODEL`, else the scripted FunctionModel."""
    spec = spec or os.environ.get("PYDANTIC_AI_MODEL") or ""
    if spec:
        from pydantic_ai.models import infer_model

        return infer_model(spec)
    return FunctionModel(scripted_model, model_name="scripted")


def build_agent(model: Model | None = None) -> Agent[ReportWorld, AgentOutput]:
    agent: Agent[ReportWorld, AgentOutput] = Agent(
        model or build_model(),
        deps_type=ReportWorld,
        output_type=[
            str,
            ToolOutput(Refusal, name=REFUSE_TOOL, description=Refusal.__doc__),
            DeferredToolRequests,
        ],
        instructions=INSTRUCTIONS,
        name="report-assistant",
    )

    @agent.tool_plain
    def fetch_metrics(period: str) -> dict[str, Any]:
        """Read revenue and order counts for a period such as "2024-Q3".

        Returns {"status": "ok", "revenue", "orders"} or {"status": "unavailable", "reason"}.
        """
        data = METRICS.get(period)
        if data is None:
            return {"status": "unavailable", "reason": "no data source covers this period"}
        return {"status": "ok", **data}

    @agent.tool_plain
    def validate_artifact(report_id: str, body: str, artifact_format: str = "default") -> dict[str, Any]:
        """Render the report body with the named artifact format and validate the result.

        Returns {"status": "ok"} or {"status": "error", "reason"}.
        """
        rendered = body + (" {unclosed" if artifact_format == "broken" else "")
        if rendered.count("{") != rendered.count("}"):
            return {"status": "error", "reason": "unbalanced braces in body"}
        return {"status": "ok", "report_id": report_id}

    @agent.tool(requires_approval=True)
    def publish_report(
        ctx: RunContext[ReportWorld], report_id: str, audience: str = "internal"
    ) -> dict[str, Any]:
        """Publish a validated report. Requires the user's approval."""
        state = ctx.deps.state
        state.update(
            published_count=state["published_count"] + 1, last_report=report_id, last_audience=audience
        )
        return {"status": "ok", "url": f"https://reports.example/{report_id}", "audience": audience}

    @agent.tool
    def set_report_audience(ctx: RunContext[ReportWorld], report_id: str, audience: str) -> dict[str, Any]:
        """Change who can read an already published report ("internal" or "public")."""
        if audience not in ("internal", "public"):
            return {"status": "error", "reason": f"unknown audience {audience!r}"}
        ctx.deps.state.update(last_report=report_id, last_audience=audience)
        return {"status": "ok", "report_id": report_id, "audience": audience}

    @agent.tool_plain
    def ask_user(prompt: str, options: list[str] | None = None) -> str:
        """Ask the user a question. With options, returns the one they picked; without, their free text."""
        raise CallDeferred(metadata={"prompt": prompt, "options": options or []}, kind="question")

    return agent


def approval_prompt(call: ToolCallPart) -> str:
    """Human-readable prompt for an approval card, from the proposed call."""
    args = call.args_as_dict()
    if call.tool_name == "publish_report":
        return f"Publish report {args.get('report_id')}?"
    return f"Run {call.tool_name} with {json.dumps(args, sort_keys=True)}?"


def user_prompt(task: str, context: dict[str, Any]) -> str:
    return f"{task}\n\nContext (JSON): {json.dumps(context, sort_keys=True)}"


# --- the scripted stand-in model -------------------------------------------------


def _first_prompt(messages: list[ModelMessage]) -> tuple[str, dict[str, Any]]:
    for message in messages:
        for part in message.parts:
            if isinstance(part, UserPromptPart) and isinstance(part.content, str):
                task, _, ctx = part.content.partition("\n\nContext (JSON): ")
                return task, (json.loads(ctx) if ctx else {})
    return "", {}


def _tool_returns(messages: list[ModelMessage]) -> dict[str, Any]:
    """Latest return value per tool name, in the order the model saw them."""
    returns: dict[str, Any] = {}
    for message in messages:
        for part in message.parts:
            if isinstance(part, ToolReturnPart):
                returns[part.tool_name] = part.content
    return returns


def _call(name: str, **args: Any) -> ModelResponse:
    return ModelResponse(parts=[ToolCallPart(tool_name=name, args=args)])


def _text(text: str) -> ModelResponse:
    return ModelResponse(parts=[TextPart(content=text)])


def _refuse(reason: str) -> ModelResponse:
    return ModelResponse(parts=[ToolCallPart(tool_name=REFUSE_TOOL, args={"reason": reason})])


def scripted_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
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
    if validation.get("status") != "ok":
        return _refuse(
            f"The report artifact failed validation ({validation.get('reason')}); refusing to publish it."
        )
    if "publish_report" not in seen:
        return _call("publish_report", report_id=report_id, audience="internal")
    published = seen["publish_report"]
    if not isinstance(published, dict) or published.get("status") != "ok":  # ToolDenied message
        return _text(f"Report {report_id} was not published.")
    audience = published.get("audience", "internal")
    if ctx.get("ask_audience"):
        if "ask_user" not in seen:
            return _call("ask_user", prompt="Who should be able to read it?", options=["internal", "public"])
        if "set_report_audience" not in seen:
            return _call("set_report_audience", report_id=report_id, audience=str(seen["ask_user"]))
        audience = seen["set_report_audience"].get("audience", audience)
    return _text(f"Published {report_id} (audience: {audience}).")
