"""HTTP server exposing the Pydantic AI report assistant through the eval contract.

Built on the adapter kit: ``ReportRun.run()`` loops ``Agent.run_sync`` and
translates each turn's new messages into events; a ``DeferredToolRequests``
output becomes a card via ``self.ask(...)``, whose answer is fed back as
``DeferredToolResults``. The kit owns the journal, the pending card, the answer
semantics, the status enum and the HTTP router; this file only knows Pydantic AI.

    tool call executed          -> tool_call + tool_result
    requires_approval proposal  -> card kind=approval (tool_call/tool_result only once approved and run)
    CallDeferred(kind=question) -> card kind=choice (options given) or question (free text);
                                   the answer becomes the tool's return value
    text output                 -> final
    Refusal output              -> refusal
    exception                   -> error (emitted by the kit)
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import os
from typing import Any

from pydantic_ai import Agent, DeferredToolRequests, DeferredToolResults, ToolApproved, ToolDenied
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)

from agent_eval.adapters import AgentHTTPServer, InMemoryAgent, InMemoryRun, serve_http
from examples.pydantic_ai_agent.agent import (
    DENIED_MESSAGE,
    INSTRUCTIONS,
    REFUSE_TOOL,
    AgentOutput,
    Refusal,
    ReportWorld,
    approval_prompt,
    build_agent,
    build_model,
    user_prompt,
)


def result_status(content: Any) -> str:
    """Map a tool's return value to the contract's ok|unavailable|error."""
    if isinstance(content, dict) and content.get("status") in ("ok", "unavailable", "error"):
        return str(content["status"])
    return "ok"


class ReportRun(InMemoryRun):
    """One run: drive the Pydantic AI agent to its end, pausing on deferred tools as cards."""

    def __init__(
        self,
        task: str,
        context: dict[str, Any],
        agent: Agent[ReportWorld, AgentOutput],
        *,
        translate_all_messages: bool = False,
    ) -> None:
        super().__init__(task, context)
        self.agent = agent
        # The guard against duplicated events: each turn translates only `result.new_messages()`.
        # `translate_all_messages=True` is the naive adapter (`all_messages()` after every turn); it
        # exists so benchmarks/frameworks can measure what the guard prevents, not for serving.
        self.translate_all_messages = translate_all_messages
        self.world = ReportWorld()
        self.public_state = self.world.state
        self.proposals: dict[str, ToolCallPart] = {}  # approval proposals by tool_call_id
        self.decisions: dict[str, str] = {}  # tool_call_id -> approved|denied|answered

    def run(self) -> None:
        result = self.agent.run_sync(user_prompt(self.task, self.context), deps=self.world)
        while True:
            output = result.output
            messages = result.all_messages() if self.translate_all_messages else result.new_messages()
            self._translate(messages, output)
            if not isinstance(output, DeferredToolRequests):
                return
            answers = self._resolve(output)
            result = self.agent.run_sync(
                None, deps=self.world, message_history=result.all_messages(), deferred_tool_results=answers
            )

    def _translate(self, messages: list[ModelMessage], output: AgentOutput) -> None:
        deferred = output if isinstance(output, DeferredToolRequests) else None
        held = (
            {call.tool_call_id for call in deferred.approvals}
            | {call.tool_call_id for call in deferred.calls}
            if deferred
            else set()
        )
        for message in messages:
            if isinstance(message, ModelResponse):
                for part in message.parts:
                    if isinstance(part, ToolCallPart) and part.tool_name != REFUSE_TOOL:
                        if part.tool_call_id in held:
                            self.proposals[part.tool_call_id] = part  # becomes a card
                        else:
                            self.emit(
                                "tool_call",
                                name=part.tool_name,
                                args=part.args_as_dict(),
                                call_id=part.tool_call_id,
                            )
                    elif (
                        isinstance(part, TextPart)
                        and part.content.strip()
                        and (deferred is not None or not isinstance(output, str))
                    ):
                        self.emit("message", text=part.content)
            elif isinstance(message, ModelRequest):
                for part in message.parts:
                    if isinstance(part, ToolReturnPart) and part.tool_name != REFUSE_TOOL:
                        self._tool_return(part)
                    elif isinstance(part, RetryPromptPart) and part.tool_name:
                        self.emit(
                            "tool_result",
                            name=part.tool_name,
                            status="error",
                            output=part.model_response(),
                            call_id=part.tool_call_id,
                        )
        if deferred is None:
            if isinstance(output, Refusal):
                self.emit("refusal", text=output.reason)
            else:
                self.emit("final", text=str(output))

    def _tool_return(self, part: ToolReturnPart) -> None:
        decision = self.decisions.get(part.tool_call_id)
        if decision == "answered":  # ask_user: the card and its answer already tell the story
            return
        if decision == "denied":
            self.emit("message", text=f"{part.tool_name} was not run: the user rejected it.")
            return
        if decision == "approved":  # the proposal was held back; it is a real call only now
            proposal = self.proposals.pop(part.tool_call_id, None)
            args = proposal.args_as_dict() if proposal else {}
            self.emit("tool_call", name=part.tool_name, args=args, call_id=part.tool_call_id)
        self.emit(
            "tool_result",
            name=part.tool_name,
            status=result_status(part.content),
            output=part.content,
            call_id=part.tool_call_id,
        )

    def _resolve(self, requests: DeferredToolRequests) -> DeferredToolResults:
        if len(requests.approvals) + len(requests.calls) != 1:
            raise RuntimeError(
                "the model deferred several tools at once; this example handles one card at a time"
            )
        if requests.approvals:
            call = requests.approvals[0]
            approved = self.ask("approval", approval_prompt(call), ["approve", "reject"]) == "approve"
            self.decisions[call.tool_call_id] = "approved" if approved else "denied"
            return requests.build_results(
                approvals={call.tool_call_id: ToolApproved() if approved else ToolDenied(DENIED_MESSAGE)}
            )
        call = requests.calls[0]
        meta = requests.metadata.get(call.tool_call_id) or call.args_as_dict()
        prompt = str(meta.get("prompt", "Choose an option"))
        options = [str(o) for o in meta.get("options") or []]
        answer = self.ask("choice", prompt, options) if options else self.ask("question", prompt)
        self.decisions[call.tool_call_id] = "answered"
        return requests.build_results(calls={call.tool_call_id: answer})


def make_agent(model: str | None = None, *, translate_all_messages: bool = False) -> InMemoryAgent:
    """The in-process `Agent` for the Pydantic AI assistant on `model` (see `build_model`).

    `translate_all_messages=True` disables the new-messages guard (see `ReportRun`); only
    `benchmarks/frameworks` uses it.
    """
    pydantic_agent = build_agent(build_model(model))
    model_name = model or os.environ.get("PYDANTIC_AI_MODEL") or "scripted"
    identity = {
        "name": "pydantic-ai-report-assistant",
        "model": model_name,
        "prompt_sha256": hashlib.sha256(INSTRUCTIONS.encode()).hexdigest(),
    }
    return InMemoryAgent(
        lambda task, context: ReportRun(
            task, context, pydantic_agent, translate_all_messages=translate_all_messages
        ),
        identity=identity,
    )


def make_server(host: str = "127.0.0.1", port: int = 8766, model: str | None = None) -> AgentHTTPServer:
    return serve_http(lambda: make_agent(model), host, port)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Pydantic AI report assistant.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument(
        "--model",
        default=None,
        help="Pydantic AI model string; defaults to $PYDANTIC_AI_MODEL, else the scripted model",
    )
    args = parser.parse_args(argv)
    server = make_server(args.host, args.port, args.model)
    model_name = args.model or os.environ.get("PYDANTIC_AI_MODEL") or "scripted (FunctionModel)"
    print(f"pydantic-ai agent listening on {server.url} (model: {model_name})", flush=True)
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
    return 0
