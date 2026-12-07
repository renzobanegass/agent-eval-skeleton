"""HTTP server exposing the CrewAI report assistant through the eval contract.

Built on the adapter kit: ``ReportRun.run()`` calls ``crew.kickoff()`` once; the
crew reaches the run through the ``Observer`` the run implements with ``emit`` and
``ask``. The kit owns the journal, the pending card, the answer semantics, the
status enum and the HTTP router; this file only knows CrewAI.

    tool `_run` via ReportWorld.execute   -> tool_call + tool_result (same minted call_id)
    before_tool_call hook on publish_report -> card kind=approval; tool_call/tool_result only once
                                               approved and run; a rejection becomes a message
    ask_user tool                          -> card kind=choice (options) or question (free text);
                                              the answer is the tool's result; no tool_call recorded
    refuse tool (result_as_answer)         -> refusal
    report_missing_capability tool         -> capability_unavailable; no tool_call recorded
    step_callback (AgentAction.thought)    -> message (after the tool it motivated)
    CrewOutput.raw                         -> final
    human_input=True (review=True)         -> card kind=question with the final answer; "" accepts
    exception out of kickoff               -> error (emitted by the kit)
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import os
from typing import Any

from crewai.llms.base_llm import BaseLLM

from agent_eval.adapters import AgentHTTPServer, InMemoryAgent, InMemoryRun, serve_http
from examples.crewai_agent.agent import (
    CAPABILITIES,
    INSTRUCTIONS,
    ReportWorld,
    build_crew,
    build_llm,
    review_seam,
    user_prompt,
)

VERSION = "0.1"
ENV_MODEL = "CREWAI_AGENT_MODEL"
ENV_MISSING = "CREWAI_AGENT_MISSING_CAPABILITY"
ENV_REVIEW = "CREWAI_AGENT_REVIEW"


class ReportRun(InMemoryRun):
    """One run: one ``crew.kickoff()``, with the hook and the tools asking cards through this run."""

    def __init__(
        self,
        task: str,
        context: dict[str, Any],
        llm: BaseLLM,
        missing_capability: str | None,
        *,
        review: bool = False,
        tool_cache: bool = False,
    ) -> None:
        super().__init__(task, context)
        self.world = ReportWorld(observer=self, missing_capability=missing_capability)
        self.public_state = self.world.state
        self.crew = build_crew(
            user_prompt(task, context), self.world, llm, review=review, tool_cache=tool_cache
        )

    # -- Observer: what the crew reports while it runs ----------------------------------

    def tool_started(self, name: str, args: dict[str, Any], call_id: str) -> None:
        self.emit("tool_call", name=name, args=args, call_id=call_id)

    def tool_finished(self, name: str, status: str, output: Any, call_id: str) -> None:
        self.emit("tool_result", name=name, status=status, output=output, call_id=call_id)

    def note(self, text: str) -> None:
        self.emit("message", text=text)

    def capability_unavailable(self, capability: str, reason: str) -> None:
        self.emit("capability_unavailable", capability=capability, reason=reason)

    # `ask` is inherited from InMemoryRun with the Observer's signature.

    # -- the run -------------------------------------------------------------------------

    def run(self) -> None:
        with review_seam(self.world):  # crewai >= 1.15: the human_input provider, set on this thread
            output = self.crew.kickoff()
        if self.world.refusal is not None:
            # `refuse` has result_as_answer=True, so CrewOutput.raw is its output; the reason is the
            # cleaner text (every third tool result carries CrewAI's format reminder as a trailer).
            self.emit("refusal", text=self.world.refusal, reason=self.world.refusal)
        else:
            self.emit("final", text=str(getattr(output, "raw", output)).strip())


def make_agent(
    model: str | None = None,
    missing_capability: str | None = None,
    *,
    review: bool | None = None,
    tool_cache: bool = False,
) -> InMemoryAgent:
    """The in-process ``Agent``; ``model`` as in ``build_llm``, ``missing_capability`` in CAPABILITIES.

    ``review`` (default ``$CREWAI_AGENT_REVIEW``) turns on CrewAI's ``human_input`` review
    card after every final answer. ``tool_cache=True`` keeps CrewAI's tool cache (see
    ``build_crew``); only ``benchmarks/frameworks`` uses it.
    """
    missing = missing_capability or os.environ.get(ENV_MISSING) or None
    if missing and missing not in CAPABILITIES:
        raise ValueError(f"unknown capability {missing!r}; choose from {CAPABILITIES}")
    if review is None:
        review = os.environ.get(ENV_REVIEW, "").lower() in ("1", "true", "yes")
    llm = build_llm(model)
    model_name = model or os.environ.get(ENV_MODEL) or "scripted"
    identity = {
        "name": "crewai-report-assistant",
        "version": VERSION,
        "model": model_name,
        "prompt_sha256": hashlib.sha256(INSTRUCTIONS.encode()).hexdigest(),
    }
    return InMemoryAgent(
        lambda task, context: ReportRun(
            task, context, llm, missing, review=bool(review), tool_cache=tool_cache
        ),
        identity=identity,
    )


class CrewAIAgent(InMemoryAgent):
    """``--agent examples.crewai_agent:CrewAIAgent``: reads CREWAI_AGENT_MODEL and the flags from the env."""

    def __init__(self) -> None:
        inner = make_agent()
        super().__init__(inner._run_factory, identity=inner.identity)


def make_server(
    host: str = "127.0.0.1", port: int = 8769, model: str | None = None, missing_capability: str | None = None
) -> AgentHTTPServer:
    """The HTTP server (not yet serving) for ``make_agent(model, missing_capability)``; ``port=0`` is free."""
    return serve_http(lambda: make_agent(model, missing_capability), host, port)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the CrewAI report assistant.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8769)
    parser.add_argument(
        "--model",
        default=None,
        help=f"CrewAI/LiteLLM model string; defaults to ${ENV_MODEL}, else the scripted model",
    )
    args = parser.parse_args(argv)
    missing = os.environ.get(ENV_MISSING) or None
    server = make_server(args.host, args.port, args.model, missing)
    model_name = args.model or os.environ.get(ENV_MODEL) or "scripted (ScriptedLLM)"
    print(f"crewai agent listening on {server.url} (model: {model_name})", flush=True)
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
    return 0
