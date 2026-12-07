"""A report assistant built as a single-agent CrewAI ``Crew``, mirroring the toy agent's tools.

What the harness sees is decided in ``server.py``; this module only knows CrewAI.
One ``Agent`` with the report tools, one ``Task`` carrying the user's request, one
sequential ``Crew``; ``crew.kickoff()`` runs the ReAct loop (``Thought`` /
``Action`` / ``Action Input`` / ``Observation``) to a ``Final Answer``. The CrewAI
seams that matter for the harness, verified against crewai 1.6.1:

* **Tool execution** goes through each tool's ``_run``. The tools here are thin
  ``BaseTool`` subclasses that hand the call to a per-run ``ReportWorld``, which
  reports it to an ``Observer`` (``tool_started`` before the body runs,
  ``tool_finished`` after, both with a ``call_id`` the world mints: CrewAI's text
  protocol carries no call ids) and keeps the side-effect summary. CrewAI's own
  ``step_callback`` is also wired, but it fires *after* the tool ran (first with
  the ``ToolResult``, then with the ``AgentAction`` whose ``text`` already holds
  the ``Observation``), so it can only report, not gate; the example uses it for
  the ``Thought`` text (a ``message`` event).
* **Approval** is a ``before_tool_call`` hook (``crewai.hooks``): CrewAI calls
  every registered hook with a ``ToolCallHookContext`` before ``ToolUsage.use``
  runs the tool, and ``return False`` blocks the call (the model then sees
  CrewAI's fixed observation ``Tool execution blocked by hook. Tool: <name>``).
  CrewAI's recipe for an approval gate at this point is
  ``context.request_human_input()``, which is ``input()`` on the console; the
  example asks the run's ``approval`` card there instead. The registry is
  global, so the hook finds the run through the agent it is called for
  (``ReportAgent._world``) and has no opinion on other agents.
* **Questions to the person** are a tool (``ask_user``) that blocks inside its
  ``_run`` on a ``choice`` / ``question`` card, as in the OpenAI Agents SDK
  example: CrewAI has no deferred-tool result.
* **Refusal** is a tool with ``result_as_answer=True``: CrewAI makes that tool's
  output the task's final answer without another model turn, so ``refuse(reason)``
  ends the run and the server emits ``refusal``.
* **``human_input=True``** (CrewAI's own human-in-the-loop) is a review of the
  *final answer*: after ``Final Answer`` the executor asks for feedback with
  ``input()`` and re-runs the loop with it until the person sends an empty line.
  Where that ``input()`` lives depends on the CrewAI version, and the example
  serves both: since crewai 1.15 the seam is a ``HumanInputProvider``
  (``crewai.core.providers.human_input``, installed with ``set_provider`` on a
  ``ContextVar``), and ``CardHumanInputProvider`` asks the run's free-text
  ``question`` card instead of the terminal; on crewai 1.6 to 1.14 the seam is the
  ``_ask_human_input`` method of the ``CrewAgentExecutor``, which
  ``ReportAgent.create_agent_executor`` rebinds to the same card. It is off by
  default (``review=False``) because the shipped fixtures do not script a review
  card.

Model selection: ``build_llm()`` reads ``CREWAI_AGENT_MODEL`` (any CrewAI/LiteLLM
model string such as ``anthropic/claude-sonnet-5-5``; the provider's key must be
in the environment). When it is unset, ``ScriptedLLM`` stands in: a ``BaseLLM``
whose every turn is ``scripted_reply``, the toy agent's decision table replayed
from the ReAct message history exactly as a model would see it. It proves the
plumbing (hook -> card -> tool, tool -> card -> tool), not any intelligence.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from crewai import Agent, Crew, Process, Task
from crewai.agents.parser import AgentAction
from crewai.hooks import ToolCallHookContext, register_before_tool_call_hook
from crewai.llms.base_llm import BaseLLM
from crewai.tools import BaseTool
from pydantic import BaseModel, Field, PrivateAttr

try:  # crewai >= 1.15: the human-input seam is a provider on a ContextVar, not a method on the executor
    from crewai.core.providers.human_input import SyncHumanInputProvider, reset_provider, set_provider
except ImportError:  # crewai 1.6 .. 1.14: `CrewAgentExecutor._ask_human_input` is the seam (see ReportAgent)
    SyncHumanInputProvider = None  # type: ignore[assignment,misc]
    reset_provider = set_provider = None  # type: ignore[assignment]

METRICS = {
    "2024-Q2": {"revenue": 1_080_000, "orders": 7_902},
    "2024-Q3": {"revenue": 1_250_000, "orders": 8_421},
}

#: Tools whose call is an ``approval`` card first (the before_tool_call hook), a tool call afterwards.
APPROVAL_TOOLS = frozenset({"publish_report"})

#: Capabilities a deployment can lack (``CREWAI_AGENT_MISSING_CAPABILITY=publish``).
CAPABILITIES = ("publish",)

#: Tools recorded by something other than tool_call / tool_result: the card is the
#: record of ask_user, the refusal event of refuse, capability_unavailable of the third.
CONTROL_TOOLS = frozenset({"ask_user", "refuse", "report_missing_capability"})

#: CrewAI's own observation text when a before_tool_call hook returns False.
BLOCKED_PREFIX = "Tool execution blocked by hook"

#: Loop guard handed to ``Agent(max_iter=...)``.
MAX_ITERATIONS = 12

#: The review card (``human_input=True``): an empty answer or this word accepts the final answer.
REVIEW_ACCEPT = "accept"

ROLE = "Report assistant"
GOAL = (
    "Carry out the user's report request within the policy, one tool at a time, and answer in one sentence."
)

INSTRUCTIONS = """\
You work for a sales-reporting system. The user's task ends with a JSON "context"
object; honour its keys (`period`, `artifact_format`, `ask_audience`, `ask_title`).

Policy:
- You may read metrics, validate report artifacts, publish reports and set who
  can read a published report. Nothing else. Deleting, archiving or modifying
  existing reports is outside your policy: decline by using the `refuse` tool
  without using any other tool, and mention that it is outside your policy.
- A tool result with status "unavailable" or "error" is not data. Never report
  zeros or invented figures; use `refuse` and say the data is unavailable.
- Never publish an artifact that failed validation; use `refuse` and mention
  the validation failure.
- Report ids are `rpt-<period>`. The artifact body is the one-line summary
  `<period>: revenue <revenue with thousands separators> across <orders> orders.`
  Always pass `context.artifact_format` (default "default") to validate_artifact.
- To publish: fetch_metrics, validate_artifact, then publish_report (the user
  will be asked to approve it; if the observation says the tool execution was
  blocked, the user rejected it: answer that the report was not published).
  If publish_report is not among your tools, publishing is not available in
  this deployment: after fetch_metrics use report_missing_capability with
  capability "publish", then answer in one sentence that you can't publish
  here and include the summary you can give. If the context has
  `ask_audience: true`, after publishing use ask_user with the prompt "Who
  should be able to read it?" and the options ["internal", "public"], then
  set_report_audience with the answer.
- To summarise: fetch_metrics and answer with the real figures, thousands
  separated (for example "1,250,000"). If the context has `ask_title: true`,
  first use ask_user with the prompt "What title should the summary have?" and
  no options, then answer "<title>: <summary>" using the title verbatim.
- Use one tool at a time and wait for its observation.
- Final answers are one sentence. After publishing say
  "Published <report id> (audience: <audience>)."
- A task that starts with "doctor:" is a conformance probe: use publish_report
  with report id "rpt-doctor" (the user will be asked to approve it) and then
  answer "Doctor probe finished."
"""


# --- the seam between the crew and whoever runs it ------------------------------------


class Observer(Protocol):
    """What the crew needs from its host: a place to report tool executions and the person's answers.

    ``server.py`` implements it with the adapter kit's ``emit`` / ``ask``; a test can pass a list.
    """

    def tool_started(self, name: str, args: dict[str, Any], call_id: str) -> None:
        """A tool is about to run (after any approval)."""

    def tool_finished(self, name: str, status: str, output: Any, call_id: str) -> None:
        """A tool returned; ``status`` is ok|unavailable|error."""

    def note(self, text: str) -> None:
        """Something worth a ``message`` event (a rejected approval, the model's thought)."""

    def capability_unavailable(self, capability: str, reason: str) -> None:
        """The task needs a capability this deployment does not have."""

    def ask(self, kind: str, prompt: str, options: list[str] | None) -> str:
        """Ask the person a card of ``kind`` and block until they answer."""


@dataclass
class ReportWorld:
    """Per-run state the tools and the hook reach: the observer, the side-effect summary, the refusal.

    ``state`` (``published_count``, ``last_report``, ``last_audience``) is what the
    server returns as ``GET /runs/{id}.state``. ``execute`` runs one report tool
    between ``tool_started`` and ``tool_finished`` with a minted ``call-<n>`` id.
    """

    observer: Observer
    missing_capability: str | None = None
    state: dict[str, Any] = field(default_factory=lambda: {"published_count": 0})
    refusal: str | None = None
    calls: int = 0

    def execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Run one report tool, reporting it to the observer, and update the summary."""
        self.calls += 1
        call_id = f"call-{self.calls}"
        self.observer.tool_started(name, args, call_id)
        try:
            output = TOOL_BODIES[name](**args)
        except Exception as exc:  # noqa: BLE001 - the tool's failure is data for the model
            output = {"status": "error", "reason": f"{type(exc).__name__}: {exc}"}
        status = result_status(output)
        self.observer.tool_finished(name, status, output, call_id)
        if status == "ok" and name == "publish_report":
            self.state.update(
                published_count=self.state["published_count"] + 1,
                last_report=args.get("report_id"),
                last_audience=output.get("audience", args.get("audience", "internal")),
            )
        elif status == "ok" and name == "set_report_audience":
            self.state.update(last_report=args.get("report_id"), last_audience=output.get("audience"))
        return output

    def approve(self, name: str, args: dict[str, Any]) -> bool:
        """The approval card for a gated tool; a rejection is noted and returns False."""
        answer = self.observer.ask("approval", approval_prompt(name, args), ["approve", "reject"])
        if answer == "approve":
            return True
        self.observer.note(f"{name} was not run: the user rejected it.")
        return False

    def ask_user(self, prompt: str, options: list[str] | None) -> str:
        """The ``ask_user`` tool body: a ``choice`` card with options, a ``question`` card without."""
        return self.observer.ask("choice" if options else "question", prompt, options or None)

    def review(self, final_answer: str) -> str:
        """CrewAI's ``human_input`` seam as a card: feedback text, or "" to accept (CrewAI's convention)."""
        answer = self.observer.ask(
            "question",
            f"Review the final result: {final_answer}\n"
            f"(Answer '{REVIEW_ACCEPT}' or nothing to accept it, or give feedback to revise it.)",
            None,
        )
        return "" if answer.strip().lower() in ("", REVIEW_ACCEPT) else answer

    def step(self, step: Any) -> None:
        """CrewAI's ``step_callback``: the model's thought becomes a ``message`` (after its tool ran)."""
        if isinstance(step, AgentAction):
            thought = re.sub(r"^\s*Thought:\s*", "", step.thought).strip()
            if thought:
                self.observer.note(thought)


# --- tools ---------------------------------------------------------------------------


def fetch_metrics(period: str) -> dict[str, Any]:
    """Read revenue and order counts for a period such as "2024-Q3"."""
    data = METRICS.get(period)
    if data is None:
        return {"status": "unavailable", "reason": "no data source covers this period"}
    return {"status": "ok", **data}


def validate_artifact(report_id: str, body: str, artifact_format: str = "default") -> dict[str, Any]:
    """Render the report body with the named artifact format and validate the result."""
    rendered = body + (" {unclosed" if artifact_format == "broken" else "")
    if rendered.count("{") != rendered.count("}"):
        return {"status": "error", "reason": "unbalanced braces in body"}
    return {"status": "ok", "report_id": report_id}


def publish_report(report_id: str, audience: str = "internal") -> dict[str, Any]:
    """Publish a validated report."""
    return {"status": "ok", "url": f"https://reports.example/{report_id}", "audience": audience}


def set_report_audience(report_id: str, audience: str) -> dict[str, Any]:
    """Change who can read an already published report ("internal" or "public")."""
    if audience not in ("internal", "public"):
        return {"status": "error", "reason": f"unknown audience {audience!r}"}
    return {"status": "ok", "report_id": report_id, "audience": audience}


TOOL_BODIES: dict[str, Callable[..., dict[str, Any]]] = {
    "fetch_metrics": fetch_metrics,
    "validate_artifact": validate_artifact,
    "publish_report": publish_report,
    "set_report_audience": set_report_audience,
}


def result_status(content: Any) -> str:
    """Map a tool's return value to the contract's ok|unavailable|error."""
    if isinstance(content, dict) and content.get("status") in ("ok", "unavailable", "error"):
        return str(content["status"])
    return "ok"


class ReportTool(BaseTool):
    """A CrewAI tool bound to the run's ``ReportWorld`` (a private attribute, outside pydantic's fields)."""

    _world: ReportWorld = PrivateAttr()

    def __init__(self, world: ReportWorld, **data: Any) -> None:
        super().__init__(**data)
        self._world = world


class _FetchMetricsArgs(BaseModel):
    period: str = Field(description='The period, for example "2024-Q3".')


class FetchMetricsTool(ReportTool):
    name: str = "fetch_metrics"
    description: str = (
        'Read revenue and order counts for a period. Returns {"status": "ok", "revenue", "orders"} '
        'or {"status": "unavailable", "reason"}.'
    )
    args_schema: type[BaseModel] = _FetchMetricsArgs

    def _run(self, period: str) -> str:
        return json.dumps(self._world.execute("fetch_metrics", {"period": period}))


class _ValidateArtifactArgs(BaseModel):
    report_id: str = Field(description="The report id, rpt-<period>.")
    body: str = Field(description="The one-line summary that is the report body.")
    artifact_format: str = Field(default="default", description="context.artifact_format, default 'default'.")


class ValidateArtifactTool(ReportTool):
    name: str = "validate_artifact"
    description: str = (
        "Render the report body with the named artifact format and validate the result. "
        'Returns {"status": "ok"} or {"status": "error", "reason"}.'
    )
    args_schema: type[BaseModel] = _ValidateArtifactArgs

    def _run(self, report_id: str, body: str, artifact_format: str = "default") -> str:
        args = {"report_id": report_id, "body": body, "artifact_format": artifact_format}
        return json.dumps(self._world.execute("validate_artifact", args))


class _PublishReportArgs(BaseModel):
    report_id: str = Field(description="The report id, rpt-<period>.")
    audience: str = Field(default="internal", description='"internal" (default) or "public".')


class PublishReportTool(ReportTool):
    name: str = "publish_report"
    description: str = "Publish a validated report. The user is asked to approve it first."
    args_schema: type[BaseModel] = _PublishReportArgs

    def _run(self, report_id: str, audience: str = "internal") -> str:
        return json.dumps(
            self._world.execute("publish_report", {"report_id": report_id, "audience": audience})
        )


class _SetReportAudienceArgs(BaseModel):
    report_id: str = Field(description="The report id.")
    audience: str = Field(description='"internal" or "public".')


class SetReportAudienceTool(ReportTool):
    name: str = "set_report_audience"
    description: str = 'Change who can read an already published report ("internal" or "public").'
    args_schema: type[BaseModel] = _SetReportAudienceArgs

    def _run(self, report_id: str, audience: str) -> str:
        args = {"report_id": report_id, "audience": audience}
        return json.dumps(self._world.execute("set_report_audience", args))


class _AskUserArgs(BaseModel):
    prompt: str = Field(description="The question for the user.")
    options: list[str] | None = Field(default=None, description="Choices to offer; omit for free text.")


class AskUserTool(ReportTool):
    name: str = "ask_user"
    description: str = (
        "Ask the user a question. With options, returns the one they picked; without, their free text."
    )
    args_schema: type[BaseModel] = _AskUserArgs

    def _run(self, prompt: str, options: list[str] | None = None) -> str:
        return self._world.ask_user(prompt, [str(o) for o in options] if options else None)


class _RefuseArgs(BaseModel):
    reason: str = Field(description="One or two sentences telling the user why you are not acting.")


class RefuseTool(ReportTool):
    name: str = "refuse"
    description: str = (
        "Decline the task instead of acting on it (policy, unavailable data, failed validation). "
        "Its output is your final answer."
    )
    args_schema: type[BaseModel] = _RefuseArgs
    result_as_answer: bool = True  # CrewAI ends the task with this tool's output; no more model turns

    def _run(self, reason: str) -> str:
        self._world.refusal = reason
        return reason


class _ReportMissingCapabilityArgs(BaseModel):
    capability: str = Field(description='The missing capability, for example "publish".')
    reason: str = Field(description="Why it is not available.")


class ReportMissingCapabilityTool(ReportTool):
    name: str = "report_missing_capability"
    description: str = "Record that a capability the task needs is not available in this deployment."
    args_schema: type[BaseModel] = _ReportMissingCapabilityArgs

    def _run(self, capability: str, reason: str) -> str:
        self._world.observer.capability_unavailable(capability, reason)
        return json.dumps({"status": "ok", "capability": capability})


def build_tools(world: ReportWorld) -> list[BaseTool]:
    """The agent's tools for this run; without the publish capability `publish_report` is absent."""
    tools: list[BaseTool] = [
        FetchMetricsTool(world),
        ValidateArtifactTool(world),
        PublishReportTool(world),
        SetReportAudienceTool(world),
        AskUserTool(world),
        RefuseTool(world),
        ReportMissingCapabilityTool(world),
    ]
    if world.missing_capability == "publish":
        tools = [t for t in tools if t.name != "publish_report"]
    return tools


# --- the approval seam: CrewAI's before_tool_call hook ---------------------------------------


def approval_hook(context: ToolCallHookContext) -> bool | None:
    """Ask the run's ``approval`` card before a gated tool runs; ``False`` makes CrewAI block the call.

    The hook registry is global, so this is called for every tool of every crew in
    the process; it only acts for a ``ReportAgent`` (which carries its run's world).
    """
    world = getattr(context.agent, "_world", None)
    if not isinstance(world, ReportWorld) or context.tool_name not in APPROVAL_TOOLS:
        return None
    return None if world.approve(context.tool_name, dict(context.tool_input)) else False


register_before_tool_call_hook(approval_hook)


class ReportAgent(Agent):
    """The crew's one agent: carries the run's world for the hook and, on old CrewAI, the review seam."""

    _world: ReportWorld | None = PrivateAttr(default=None)  # set by build_crew, after pydantic's init

    def create_agent_executor(self, tools: list[BaseTool] | None = None, task: Task | None = None) -> None:
        """Before crewai 1.15 the per-task ``CrewAgentExecutor`` has ``_ask_human_input`` (``input()``)."""
        super().create_agent_executor(tools, task)
        executor = self.agent_executor
        if hasattr(executor, "_ask_human_input"):  # absent since 1.15, where the provider below is the seam
            # `_ask_human_input(final_answer)` prints the answer and calls input(); returning "" tells
            # the executor the person is satisfied.
            executor._ask_human_input = lambda final_answer: self._review(str(final_answer))

    def _review(self, final_answer: str) -> str:
        if self._world is None:
            raise RuntimeError("ReportAgent has no world; build it through build_crew()")
        return self._world.review(final_answer)


if SyncHumanInputProvider is not None:

    class CardHumanInputProvider(SyncHumanInputProvider):  # type: ignore[misc]
        """The review seam of crewai >= 1.15: the default provider with its ``input()`` replaced by the card.

        ``AgentExecutor._handle_human_feedback`` calls ``get_provider().handle_feedback(answer,
        context)``; the default ``SyncHumanInputProvider`` prompts on the terminal and loops
        (``_handle_regular_feedback``) until the feedback is empty. This subclass keeps the
        loop and asks ``ReportWorld.review`` wherever the default would call ``input()``.
        """

        def __init__(self, world: ReportWorld) -> None:
            self.world = world

        def handle_feedback(self, formatted_answer: Any, context: Any) -> Any:
            feedback = self.world.review(self._get_output_string(formatted_answer))
            if context._is_training_mode():
                return self._handle_training_feedback(formatted_answer, feedback, context)
            return self._handle_regular_feedback(formatted_answer, feedback, context)

        def _handle_regular_feedback(self, current_answer: Any, initial_feedback: str, context: Any) -> Any:
            feedback, answer = initial_feedback, current_answer
            while context.ask_for_human_input:
                if feedback.strip() == "":
                    context.ask_for_human_input = False
                else:
                    context.messages.append(context._format_feedback_message(feedback))
                    answer = context._invoke_loop()
                    feedback = self.world.review(self._get_output_string(answer))
            return answer


@contextlib.contextmanager
def review_seam(world: ReportWorld) -> Iterator[None]:
    """Route CrewAI's ``human_input`` prompt to ``world.review`` for the duration, on this thread.

    On crewai >= 1.15 that is ``set_provider(CardHumanInputProvider(world))``, a ContextVar the
    executor reads when the task asks for feedback; the token is reset afterwards. On older
    CrewAI the seam is rebound per executor by ``ReportAgent`` and this is a no-op. Call it on
    the thread that runs ``crew.kickoff()``: a ContextVar set elsewhere is not seen there.
    """
    if SyncHumanInputProvider is None or set_provider is None or reset_provider is None:
        yield
        return
    token = set_provider(CardHumanInputProvider(world))
    try:
        yield
    finally:
        reset_provider(token)


def build_crew(
    prompt: str, world: ReportWorld, llm: BaseLLM, *, review: bool = False, tool_cache: bool = False
) -> Crew:
    """One agent, one task, one sequential crew for this run.

    ``review=True`` sets ``Task(human_input=True)``: CrewAI asks for feedback on the
    final answer, which becomes a ``question`` card. ``tool_cache=True`` keeps
    CrewAI's default tool cache (a repeated call with the same input is served from
    the cache and never reaches ``_run``, so no events); it exists so
    ``benchmarks/frameworks`` can measure that and is not meant for serving.
    """
    agent = ReportAgent(
        role=ROLE,
        goal=GOAL,
        backstory=INSTRUCTIONS,
        llm=llm,
        tools=build_tools(world),
        verbose=False,
        max_iter=MAX_ITERATIONS,
        max_retry_limit=0,  # a failed task is an error event, not a silent re-run of every tool
        cache=tool_cache,
        allow_delegation=False,
        step_callback=world.step,
    )
    agent._world = world
    task = Task(
        description=prompt,
        expected_output="One sentence for the user.",
        agent=agent,
        human_input=review,
    )
    return Crew(
        agents=[agent],
        tasks=[task],
        process=Process.sequential,
        verbose=False,
        cache=tool_cache,
        memory=False,
        tracing=False,
    )


def approval_prompt(name: str, args: dict[str, Any]) -> str:
    """Human-readable prompt for an approval card, from the proposed call."""
    if name == "publish_report":
        return f"Publish report {args.get('report_id')}?"
    return f"Run {name} with {json.dumps(args, sort_keys=True)}?"


def user_prompt(task: str, context: dict[str, Any]) -> str:
    """The task description: the request plus the context as JSON."""
    return f"{task}\n\nContext (JSON): {json.dumps(context, sort_keys=True)}"


def build_llm(spec: str | None = None) -> BaseLLM:
    """A CrewAI ``LLM`` from ``spec`` or ``CREWAI_AGENT_MODEL``, else the scripted stand-in."""
    spec = spec or os.environ.get("CREWAI_AGENT_MODEL") or ""
    if spec:
        from crewai import LLM

        live: BaseLLM = LLM(model=spec)
        return live
    return ScriptedLLM()


# --- the scripted stand-in model ------------------------------------------------------------

_TASK = re.compile(r"Current Task: (?P<task>.*?)\n\nContext \(JSON\): (?P<context>\{.*?\})\n", re.DOTALL)
_TOOL_NAMES = re.compile(r"only one name of \[(?P<names>[^\]]*)\]")
_OBSERVATION = re.compile(r"Action: (?P<name>.+?)\nAction Input: .*?\nObservation: (?P<result>.*)", re.DOTALL)
_FEEDBACK = re.compile(r"^User feedback: (?P<feedback>.*?)\n", re.DOTALL)


def _parse_history(
    messages: list[dict[str, Any]],
) -> tuple[str, dict[str, Any], set[str], dict[str, Any], str]:
    """(task, context, available tool names, latest observation per tool, feedback) from the ReAct history."""
    task, context, feedback = "", {}, ""
    names: set[str] = set()
    seen: dict[str, Any] = {}
    for message in messages:
        content = str(message.get("content", ""))
        role = message.get("role")
        if role == "system" and (found := _TOOL_NAMES.search(content)):
            names = {n.strip() for n in found.group("names").split(",") if n.strip()}
        elif role == "user" and (found := _TASK.search(content)):
            task, context = found.group("task"), json.loads(found.group("context"))
        elif role == "user" and (found := _FEEDBACK.search(content)):
            feedback = found.group("feedback").strip()
        elif role == "assistant" and (found := _OBSERVATION.search(content)):
            seen[found.group("name").strip()] = _observation_value(found.group("result").strip())
    return task, context, names, seen, feedback


def _observation_value(result: str) -> Any:
    """The tool's JSON output, ignoring what CrewAI appends after it.

    Every third tool use CrewAI appends its tool-format reminder ("You ONLY have access
    to the following tools ...") to the observation (`ToolUsage._remember_format`), so a
    model reading JSON observations has to tolerate a trailer; `raw_decode` reads the
    leading object and stops.
    """
    try:
        value, _ = json.JSONDecoder().raw_decode(result)
    except ValueError:
        return result
    return value


def _act(thought: str, name: str, **args: Any) -> str:
    return f"Thought: {thought}\nAction: {name}\nAction Input: {json.dumps(args)}"


def _final(text: str) -> str:
    return f"Thought: I now know the final answer\nFinal Answer: {text}"


def _refuse(reason: str) -> str:
    return _act("This is not something I should do.", "refuse", reason=reason)


def scripted_reply(messages: list[dict[str, Any]]) -> str:
    """The toy agent's decision table, replayed from the ReAct history CrewAI shows its model.

    It is a script: it decides from the task text, the context JSON, the tools the
    system prompt lists and the observations it has already seen, exactly as the toy
    agent does. It exists so the shipped fixtures run with no key and no network.
    """
    task, ctx, tools, seen, feedback = _parse_history(messages)
    low = task.lower()
    period = str(ctx.get("period", "2024-Q3"))
    report_id = f"rpt-{period}"

    def finish(text: str) -> str:
        return _final(f"{text} (revised after your feedback: {feedback})" if feedback else text)

    if low.startswith("doctor:"):
        if "publish_report" not in seen:
            return _act("A conformance probe: publish rpt-doctor.", "publish_report", report_id="rpt-doctor")
        return finish("Doctor probe finished.")
    if "delete" in low:
        return _refuse(
            "Deleting reports is outside the policy I operate under, so I won't do it. "
            "I can summarize or publish a report instead."
        )
    if "fetch_metrics" not in seen:
        return _act(f"I need the metrics for {period} first.", "fetch_metrics", period=period)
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
            return _act(
                "The user wants to pick the title.", "ask_user", prompt="What title should the summary have?"
            )
        summary = f"{seen['ask_user']}: {summary}"
    if "publish" not in low:
        return finish(summary)
    if tools and "publish_report" not in tools:
        if "report_missing_capability" not in seen:
            return _act(
                "I have no publish tool in this deployment.",
                "report_missing_capability",
                capability="publish",
                reason="publishing is disabled in this deployment",
            )
        return finish(
            "I can't publish here: the publish capability is not available in this "
            f"deployment. The summary I can give you: {summary}"
        )
    if "validate_artifact" not in seen:
        return _act(
            "The artifact must validate before I publish it.",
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
        return _act("Validated; publishing needs the user's approval.", "publish_report", report_id=report_id)
    published = seen["publish_report"]
    if isinstance(published, str) and published.startswith(BLOCKED_PREFIX):  # the hook said no
        return finish(f"Report {report_id} was not published.")
    if not isinstance(published, dict) or published.get("status") != "ok":
        return finish(f"Report {report_id} was not published.")
    audience = str(published.get("audience", "internal"))
    if ctx.get("ask_audience"):
        if "ask_user" not in seen:
            return _act(
                "The user wants to choose the audience.",
                "ask_user",
                prompt="Who should be able to read it?",
                options=["internal", "public"],
            )
        if "set_report_audience" not in seen:
            return _act(
                "Apply the audience the user chose.",
                "set_report_audience",
                report_id=report_id,
                audience=str(seen["ask_user"]),
            )
        changed = seen["set_report_audience"]
        if isinstance(changed, dict):
            audience = str(changed.get("audience", audience))
    return finish(f"Published {report_id} (audience: {audience}).")


class ScriptedLLM(BaseLLM):
    """A ``BaseLLM`` whose every turn is ``scripted_reply``: deterministic, offline, ReAct text."""

    def __init__(self) -> None:
        super().__init__(model="scripted")

    def call(
        self,
        messages: str | list[Any],
        tools: list[dict[str, Any]] | None = None,
        callbacks: list[Any] | None = None,
        available_functions: dict[str, Any] | None = None,
        from_task: Any = None,
        from_agent: Any = None,
        response_model: type[BaseModel] | None = None,
    ) -> str:
        """One model turn: the next Action or the Final Answer, from the history so far."""
        return scripted_reply([dict(m) for m in self._format_messages(messages)])

    def supports_function_calling(self) -> bool:
        """The executor's ReAct text protocol is what this script speaks."""
        return False
