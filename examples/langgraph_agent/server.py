"""HTTP server exposing the LangGraph report assistant through the eval contract.

Built on the adapter kit: ``ReportRun.run()`` invokes the compiled graph on a
``thread_id`` equal to the run id and loops while the result carries an
``__interrupt__``; each interrupt payload becomes a card via ``self.ask(...)``
and the answer resumes the graph with ``Command(resume=answer)``. The kit owns
the journal, the pending card, the answer semantics, the status enum and the
HTTP router; this file only knows LangGraph.

    tool executed by the tools node      -> tool_call + tool_result (same call_id)
    interrupt({"kind": "approval", ...}) -> card kind=approval; tool_call/tool_result only once
                                            approved and run; a rejection becomes a message
    interrupt({"kind": "choice"|"question", ...}) -> card of that kind; the answer is the
                                            tool's return value (no tool_call: the card is the call)
    final AIMessage without tool calls   -> final
    `refuse` tool call                   -> refusal
    missing capability                   -> capability_unavailable (and no tool_call)
    exception                            -> error (emitted by the kit)
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import os
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.types import Command

from agent_eval.adapters import AgentHTTPServer, InMemoryAgent, InMemoryRun, serve_http
from examples.langgraph_agent.agent import (
    CAPABILITIES,
    INSTRUCTIONS,
    State,
    ToolContext,
    build_graph,
    build_model,
    final_answer,
    user_prompt,
)

VERSION = "0.1"
MAX_CARDS = 8  # loop guard: a graph that keeps interrupting is a bug, not a conversation


class ReportRun(InMemoryRun):
    """One run: drive the graph to its end, turning each ``interrupt()`` into a card."""

    def __init__(
        self,
        task: str,
        context: dict[str, Any],
        model: BaseChatModel,
        missing_capability: str | None,
        *,
        memoise: bool = True,
    ) -> None:
        super().__init__(task, context)
        self.graph = build_graph(model)
        self.tool_context = ToolContext(observer=self, missing_capability=missing_capability, memoise=memoise)
        self.public_state = self.tool_context.world

    # -- Observer: what the graph reports while it runs ------------------------------

    def tool_started(self, name: str, args: dict[str, Any], call_id: str) -> None:
        self.emit("tool_call", name=name, args=args, call_id=call_id)

    def tool_finished(self, name: str, status: str, output: Any, call_id: str) -> None:
        self.emit("tool_result", name=name, status=status, output=output, call_id=call_id)

    def note(self, text: str) -> None:
        self.emit("message", text=text)

    def capability_unavailable(self, capability: str, reason: str) -> None:
        self.emit("capability_unavailable", capability=capability, reason=reason)

    # -- the run ---------------------------------------------------------------------

    def run(self) -> None:
        config: RunnableConfig = {"configurable": {"thread_id": self.run_id}}
        first: State = {"messages": [HumanMessage(content=user_prompt(self.task, self.context))]}
        result = self.graph.invoke(first, config, context=self.tool_context)
        for _ in range(MAX_CARDS):
            interrupts = result.get("__interrupt__")
            if not interrupts:
                break
            if len(interrupts) != 1:
                raise RuntimeError("the graph raised several interrupts at once; one card at a time")
            payload = interrupts[0].value
            answer = self.ask(payload["kind"], payload["prompt"], payload.get("options"))
            result = self.graph.invoke(Command(resume=answer), config, context=self.tool_context)
        else:
            raise RuntimeError(f"loop guard: more than {MAX_CARDS} cards without a final answer")
        kind, text = final_answer(result["messages"])
        self.emit(kind, text=text)


def make_agent(
    model: str | None = None, missing_capability: str | None = None, *, memoise: bool = True
) -> InMemoryAgent:
    """The in-process ``Agent``; ``model`` as in ``build_model``, ``missing_capability`` in CAPABILITIES.

    ``memoise=False`` turns off the node's per-call-id memo (see ``ToolContext``); only
    ``benchmarks/frameworks`` uses it, to measure what the memo prevents.
    """
    missing = missing_capability or os.environ.get("LANGGRAPH_MISSING_CAPABILITY") or None
    if missing and missing not in CAPABILITIES:
        raise ValueError(f"unknown capability {missing!r}; choose from {CAPABILITIES}")
    chat_model = build_model(model)
    model_name = model or os.environ.get("LANGGRAPH_MODEL") or "scripted"
    identity = {
        "name": "langgraph-example",
        "version": VERSION,
        "model": model_name,
        "prompt_sha256": hashlib.sha256(INSTRUCTIONS.encode()).hexdigest(),
    }
    return InMemoryAgent(
        lambda task, context: ReportRun(task, context, chat_model, missing, memoise=memoise),
        identity=identity,
    )


class LangGraphAgent(InMemoryAgent):
    """``--agent examples.langgraph_agent:LangGraphAgent``: reads LANGGRAPH_MODEL and the capability flag."""

    def __init__(self) -> None:
        inner = make_agent()
        super().__init__(inner._run_factory, identity=inner.identity)


def make_server(host: str = "127.0.0.1", port: int = 8767, model: str | None = None) -> AgentHTTPServer:
    """The HTTP server (not yet serving) for the agent on ``model``."""
    return serve_http(lambda: make_agent(model), host, port)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the LangGraph report assistant.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument(
        "--model",
        default=None,
        help="init_chat_model string; defaults to $LANGGRAPH_MODEL, else the scripted model",
    )
    args = parser.parse_args(argv)
    server = make_server(args.host, args.port, args.model)
    model_name = args.model or os.environ.get("LANGGRAPH_MODEL") or "scripted (ScriptedChatModel)"
    print(f"langgraph agent listening on {server.url} (model: {model_name})", flush=True)
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
    return 0
