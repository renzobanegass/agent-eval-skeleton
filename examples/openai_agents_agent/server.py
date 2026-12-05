"""HTTP server exposing the OpenAI Agents SDK report assistant through the eval contract.

Built on the adapter kit: ``ReportRun.run()`` calls ``Runner.run_sync`` and, while
the result carries ``interruptions`` (tools declared ``needs_approval=True``),
turns each one into an ``approval`` card via ``self.ask(...)``, records the answer
on ``result.to_state()`` with ``state.approve`` / ``state.reject`` and resumes with
``Runner.run_sync(agent, state)``. Tool events are emitted live from the SDK's
``RunHooks`` (``on_tool_start`` / ``on_tool_end``), so they appear in the journal
as they happen, not in a batch at the end. The kit owns the journal, the pending
card, the answer semantics, the status enum and the HTTP router; this file only
knows the Agents SDK.

    tool executed                    -> tool_call + tool_result (same call_id, from the hooks)
    needs_approval interruption      -> card kind=approval; tool_call/tool_result only once approved and run
    ask_user tool                    -> card kind=choice (options given) or question (free text);
                                        the answer is the tool's return value; no tool_call recorded
    report_missing_capability tool   -> capability_unavailable; no tool_call recorded
    Reply(kind="final")              -> final
    Reply(kind="refusal")            -> refusal
    text alongside tool calls        -> message
    exception out of Runner.run_sync -> error (emitted by the kit)
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import os
from typing import Any

from agents import Agent, RunConfig, RunContextWrapper, RunHooks, Runner
from agents.items import ModelResponse, RunItem, ToolCallItem, ToolCallOutputItem
from agents.tool import Tool

from agent_eval.adapters import AgentHTTPServer, InMemoryAgent, InMemoryRun, serve_http
from examples.openai_agents_agent.agent import (
    DENIED_MESSAGE,
    INSTRUCTIONS,
    MAX_TURNS,
    SILENT_TOOLS,
    Reply,
    ReportWorld,
    approval_prompt,
    build_agent,
    build_run_config,
    parse_json,
    user_prompt,
)


def result_status(output: Any) -> str:
    """Map a tool's (parsed) output to the contract's ok|unavailable|error."""
    if isinstance(output, dict) and output.get("status") in ("ok", "unavailable", "error"):
        return str(output["status"])
    return "ok"


class _EventHooks(RunHooks[ReportWorld]):
    """Translate the SDK's lifecycle into events on the run, as they happen.

    `tool_events=False` leaves tool_call / tool_result to `ReportRun._translate_items`
    (the naive `new_items` translation the benchmarks measure).
    """

    def __init__(self, run: ReportRun, *, tool_events: bool = True) -> None:
        self.run = run
        self.tool_events = tool_events

    async def on_tool_start(
        self, context: RunContextWrapper[ReportWorld], agent: Agent[ReportWorld], tool: Tool
    ) -> None:
        if tool.name in SILENT_TOOLS or not self.tool_events:
            return
        args = parse_json(getattr(context, "tool_arguments", "{}"))
        self.run.emit(
            "tool_call",
            name=tool.name,
            args=args if isinstance(args, dict) else {},
            call_id=getattr(context, "tool_call_id", None),
        )

    async def on_tool_end(
        self, context: RunContextWrapper[ReportWorld], agent: Agent[ReportWorld], tool: Tool, result: Any
    ) -> None:
        if tool.name in SILENT_TOOLS or not self.tool_events:
            return
        output = parse_json(result)
        self.run.emit(
            "tool_result",
            name=tool.name,
            status=result_status(output),
            output=output,
            call_id=getattr(context, "tool_call_id", None),
        )

    async def on_llm_end(
        self, context: RunContextWrapper[ReportWorld], agent: Agent[ReportWorld], response: ModelResponse
    ) -> None:
        # Text the model produced next to tool calls is commentary, not the answer.
        if not any(getattr(item, "type", None) == "function_call" for item in response.output):
            return
        for item in response.output:
            if getattr(item, "type", None) != "message":
                continue
            text = "".join(
                getattr(part, "text", "")
                for part in getattr(item, "content", [])
                if part.type == "output_text"
            ).strip()
            if text:
                self.run.emit("message", text=text)


class ReportRun(InMemoryRun):
    """One run: drive the SDK agent to its end, pausing on interruptions and ask_user as cards."""

    def __init__(
        self,
        task: str,
        context: dict[str, Any],
        agent: Agent[ReportWorld],
        run_config: RunConfig,
        *,
        events_from: str = "hooks",
    ) -> None:
        super().__init__(task, context)
        self.agent = agent
        self.run_config = run_config
        # The guard against duplicated events: tool events come from `RunHooks` as tools run.
        # `events_from="new_items"` is the naive adapter (translate `result.new_items` after every
        # `run_sync`); it exists so benchmarks/frameworks can measure what the guard prevents.
        if events_from not in ("hooks", "new_items"):
            raise ValueError(f"events_from must be 'hooks' or 'new_items', got {events_from!r}")
        self.events_from = events_from
        self.world = ReportWorld(ask_user=self._ask_user, report_unavailable=self._report_unavailable)
        self.public_state = self.world.state

    # -- callbacks the tools reach the person through ---------------------------------

    def _ask_user(self, prompt: str, options: list[str] | None) -> str:
        return self.ask("choice", prompt, options) if options else self.ask("question", prompt)

    def _report_unavailable(self, capability: str, reason: str) -> None:
        self.emit("capability_unavailable", capability=capability, reason=reason)

    # -- the loop -----------------------------------------------------------------------

    def _translate_items(self, items: list[RunItem]) -> None:
        """The naive translation of `result.new_items` (only when `events_from == "new_items"`)."""
        names: dict[str, str] = {}
        for item in items:
            raw: Any = item.raw_item
            if isinstance(item, ToolCallItem):
                call_id, name = getattr(raw, "call_id", None), getattr(raw, "name", "")
                names[str(call_id)] = name
                if name in SILENT_TOOLS:
                    continue
                args = parse_json(getattr(raw, "arguments", "{}"))
                self.emit(
                    "tool_call", name=name, args=args if isinstance(args, dict) else {}, call_id=call_id
                )
            elif isinstance(item, ToolCallOutputItem):
                call_id = raw.get("call_id") if isinstance(raw, dict) else getattr(raw, "call_id", None)
                name = names.get(str(call_id), "")
                if name in SILENT_TOOLS:
                    continue
                output = parse_json(item.output)
                self.emit(
                    "tool_result", name=name, status=result_status(output), output=output, call_id=call_id
                )

    def run(self) -> None:
        hooks = _EventHooks(self, tool_events=self.events_from == "hooks")
        result = Runner.run_sync(
            self.agent,
            user_prompt(self.task, self.context),
            context=self.world,
            hooks=hooks,
            run_config=self.run_config,
            max_turns=MAX_TURNS,
        )
        if self.events_from == "new_items":
            self._translate_items(result.new_items)
        while result.interruptions:
            state = result.to_state()
            for item in result.interruptions:  # one card at a time; each ask returns before the next
                prompt = approval_prompt(item.name, item.arguments)
                if self.ask("approval", prompt, ["approve", "reject"]) == "approve":
                    state.approve(item)
                else:
                    state.reject(item, rejection_message=DENIED_MESSAGE)
                    self.emit("message", text=f"{item.name} was not run: the user rejected it.")
            result = Runner.run_sync(
                self.agent,
                state,
                context=self.world,
                hooks=hooks,
                run_config=self.run_config,
                max_turns=MAX_TURNS,
            )
            if self.events_from == "new_items":
                self._translate_items(result.new_items)
        reply = result.final_output
        if isinstance(reply, Reply) and reply.kind == "refusal":
            self.emit("refusal", text=reply.text)
        else:
            self.emit("final", text=reply.text if isinstance(reply, Reply) else str(reply))


def make_agent(
    model: str | None = None, missing_capability: str | None = None, *, events_from: str = "hooks"
) -> InMemoryAgent:
    """The in-process `Agent` for the Agents SDK assistant on `model` (see `build_run_config`).

    `events_from="new_items"` disables the hooks guard (see `ReportRun`); only
    `benchmarks/frameworks` uses it.
    """
    sdk_agent = build_agent(missing_capability)
    run_config = build_run_config(model)
    model_name = model or os.environ.get("OPENAI_AGENTS_MODEL") or "scripted"
    identity = {
        "name": "openai-agents-report-assistant",
        "model": model_name,
        "prompt_sha256": hashlib.sha256(INSTRUCTIONS.encode()).hexdigest(),
    }
    return InMemoryAgent(
        lambda task, context: ReportRun(task, context, sdk_agent, run_config, events_from=events_from),
        identity=identity,
    )


def from_env() -> InMemoryAgent:
    """Factory for `--agent examples.openai_agents_agent.server:from_env`.

    Reads `OPENAI_AGENTS_MODEL` (unset: the scripted model) and
    `OPENAI_AGENTS_MISSING_CAPABILITY` (e.g. `publish`).
    """
    return make_agent(missing_capability=os.environ.get("OPENAI_AGENTS_MISSING_CAPABILITY") or None)


def make_server(
    host: str = "127.0.0.1", port: int = 8767, model: str | None = None, missing_capability: str | None = None
) -> AgentHTTPServer:
    """The HTTP server for `make_agent(model, missing_capability)`; `port=0` picks a free port."""
    return serve_http(lambda: make_agent(model, missing_capability), host, port)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the OpenAI Agents SDK report assistant.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument(
        "--model",
        default=None,
        help="model name for the SDK's default provider; defaults to $OPENAI_AGENTS_MODEL, else scripted",
    )
    args = parser.parse_args(argv)
    missing = os.environ.get("OPENAI_AGENTS_MISSING_CAPABILITY") or None
    server = make_server(args.host, args.port, args.model, missing)
    model_name = args.model or os.environ.get("OPENAI_AGENTS_MODEL") or "scripted (ScriptedReportModel)"
    print(f"openai-agents agent listening on {server.url} (model: {model_name})", flush=True)
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
    return 0
