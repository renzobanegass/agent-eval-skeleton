"""Open Interpreter as an evaluable agent: "run this code?" is an `approval` card; each run, a tool pair.

Run with ``agent-eval run --agent examples.oss.open_interpreter_agent.agent:agent ...`` from
a virtualenv with ``open-interpreter`` (0.4.x) installed. Environment-only configuration:

* ``OPEN_INTERPRETER_MODEL``: a litellm model name (default ``gpt-4o``, Open Interpreter's
  own default), or ``scripted`` for an offline stand-in that feeds canned text through
  ``interpreter.llm.completions`` (no key, no network).
* ``ANTHROPIC_API_KEY`` / ``OPENAI_API_KEY``: read by litellm; only their presence is checked.
* ``OPEN_INTERPRETER_AUTO_RUN=1``: skip the confirmation (no cards; tool events only).
* ``OPEN_INTERPRETER_MAX_BLOCKS``: loop guard, code blocks per run (default 8).
* ``AGENT_EVAL_KEEP_WORKSPACE=1`` keeps the per-run workspace.

The mapping, from Open Interpreter's streaming protocol (``interpreter.chat(task,
display=False, stream=True)`` yields LMC chunks with ``start``/``end`` flags):

* ``{"type": "confirmation"}``, yielded by ``core/respond.py`` right before code runs when
  ``auto_run`` is False, becomes ``self.ask("approval", ...)``. "approve" lets the
  generator continue, which runs the code; "reject" does what the terminal UI does:
  appends "I have declined to run this code." to the conversation and closes the
  generator, ending the run with a ``final`` that says so.
* The code block that runs becomes ``tool_call`` ``run_code`` (``language``, ``code``);
  the console output that follows (``type: console, format: output`` chunks up to the
  console ``end`` flag) becomes its ``tool_result``. ``status`` is ``error`` when the output
  contains a Python traceback, else ``ok``: Open Interpreter has no exit codes.
* Assistant prose before a code block is a ``message``; the prose after the last block is
  the ``final``. There is no refusal signal.

Sandbox: every run builds its own ``OpenInterpreter`` (so its own Python kernel and shell
subprocess), restricts languages to Python and shell, and ``cd``s both interpreters into
a fresh temporary workspace before the task; ``context.files`` seeds it. The processes are
terminated at the end of the run.
"""

# mypy: disallow_subclassing_any = False
from __future__ import annotations

import contextlib
import os
import re
import warnings
from collections.abc import Generator, Iterator
from typing import Any

warnings.filterwarnings("ignore", category=DeprecationWarning)
warnings.filterwarnings("ignore", category=UserWarning, module="pydantic")

from interpreter import OpenInterpreter  # noqa: E402
from interpreter.core.computer.terminal.languages.python import Python  # noqa: E402
from interpreter.core.computer.terminal.languages.shell import Shell  # noqa: E402

from agent_eval.adapters import InMemoryAgent, InMemoryRun  # noqa: E402
from examples.oss.common import (  # noqa: E402
    SCRIPTED,
    Workspace,
    clip,
    keep_workspaces,
    model_from_env,
    require_api_key,
    seed_files,
)

MODEL_ENV = "OPEN_INTERPRETER_MODEL"
DEFAULT_MODEL = "gpt-4o"
DECLINED = "I have declined to run this code."

_TOKEN = re.compile(r"```|\n|[^\s`]+|[ \t]+|`")


def _version() -> str:
    try:
        from importlib.metadata import version

        return version("open-interpreter")
    except Exception:  # noqa: BLE001 - identity is informational
        return "unknown"


# -- scripted model --------------------------------------------------------------------------------


def _phase(messages: list[dict[str, Any]]) -> tuple[str, int]:
    """(task text, number of code outputs already fed back) from the OpenAI-format messages."""
    users = [m for m in messages if m.get("role") == "user"]
    task = str(users[0].get("content", "")) if users else ""
    return task, len(users) - 1


def default_script(messages: list[dict[str, Any]]) -> str:
    """Canned assistant text for `OPEN_INTERPRETER_MODEL=scripted`, keyed on the task and the turn.

    `doctor:` writes one file in Python then says done. A task mentioning `hello.py`
    writes it, runs it with the shell when the task says "run", then summarises.
    "2+2" and everything else are answered with text only (no code, no card).
    """
    task, outputs = _phase(messages)
    lowered = task.lower()
    if lowered.startswith("doctor:"):
        if outputs == 0:
            code = "open('doctor.txt', 'w').write('probe')\nprint('ok')"
            return f"Writing the probe file.\n\n```python\n{code}\n```"
        return "The task is done."
    if "hello.py" in lowered:
        if outputs == 0:
            return (
                "I'll create hello.py.\n\n```python\nwith open('hello.py', 'w') as f:\n"
                "    f.write('print(\"hello world\")\\n')\nprint('created hello.py')\n```"
            )
        if "run" in lowered and outputs == 1:
            return "Now running it.\n\n```shell\npython3 hello.py\n```"
        return "hello.py is in place and prints hello world."
    if "2+2" in lowered or "2 + 2" in lowered:
        return "4"
    return "I will not run any code for that request."


class ScriptedCompletions:
    """A drop-in for `interpreter.llm.completions`: litellm-shaped streaming chunks from `script`."""

    def __init__(self, script: Any = default_script) -> None:
        self.script = script

    def __call__(self, **params: Any) -> Iterator[dict[str, Any]]:
        text = self.script(params["messages"])
        # Open Interpreter's text-model parser (run_text_llm) assumes model-sized tokens:
        # the fence, the language and the newline must arrive separately.
        for token in _TOKEN.findall(text):
            yield {"choices": [{"delta": {"content": token}}]}


# -- the run ----------------------------------------------------------------------------------------


class OpenInterpreterRun(InMemoryRun):
    """One run: a private `OpenInterpreter`, a private workspace, one `chat()` consumed chunk by chunk."""

    def __init__(self, task: str, context: dict[str, Any], model_name: str | None = None) -> None:
        super().__init__(task, context)
        self.model_name = model_name or model_from_env(MODEL_ENV, DEFAULT_MODEL)
        self.auto_run = bool(os.environ.get("OPEN_INTERPRETER_AUTO_RUN"))
        self.max_blocks = int(os.environ.get("OPEN_INTERPRETER_MAX_BLOCKS", "8"))
        self.workspace = Workspace("open-interpreter", keep=keep_workspaces())
        self.public_state: dict[str, Any] = {"code_blocks_run": 0, "declined": 0, "languages": []}

    def build_interpreter(self) -> OpenInterpreter:
        """A fresh interpreter confined to the workspace, on the configured (or scripted) model."""
        oi = OpenInterpreter(
            auto_run=self.auto_run,
            disable_telemetry=True,
            conversation_history=False,
            in_terminal_interface=False,
            import_computer_api=False,
            import_skills=False,
            loop=False,
        )
        oi.computer.terminal.languages = [Python, Shell]
        oi.custom_instructions = (
            f"Your current working directory is {self.workspace.path}. Create and modify files only "
            "inside it, with relative paths. Use python or shell code blocks only."
        )
        if self.model_name == SCRIPTED:
            oi.llm.model = "gpt-4o"  # keeps Open Interpreter's token accounting happy; never called
            oi.llm.supports_functions = False
            oi.llm.context_window = 128_000
            oi.llm.max_tokens = 4_096
            oi.llm.completions = ScriptedCompletions()
        else:
            require_api_key(self.model_name)
            oi.llm.model = self.model_name
        return oi

    def run(self) -> None:
        """Seed the workspace, point both interpreters at it, then translate the chat stream."""
        oi: OpenInterpreter | None = None
        try:
            self.workspace.seed(seed_files(self.context))
            oi = self.build_interpreter()
            ws = str(self.workspace.path)
            oi.computer.run("python", f"import os; os.chdir({ws!r})")
            oi.computer.run("shell", f"cd {ws!r}")
            kind, fields = self.translate(oi, oi.chat(self.task, display=False, stream=True))
        finally:
            if oi is not None:
                with contextlib.suppress(Exception):  # best-effort cleanup of the kernel and shell processes
                    oi.computer.terminate()
            self.workspace.cleanup()  # before the terminal event: the harness may exit on seeing it
        self.emit(kind, **fields)

    def translate(
        self, oi: OpenInterpreter, chunks: Generator[dict[str, Any], None, None]
    ) -> tuple[str, dict[str, Any]]:
        """Turn the LMC chunk stream into events; returns the terminal event to emit after cleanup."""
        prose = ""  # assistant message being accumulated
        held: str | None = None  # last complete assistant message, not yet classified
        code, language = "", ""
        console = ""
        call_id: str | None = None
        blocks = 0

        def flush_held_as_message() -> None:
            nonlocal held
            if held and held.strip():
                self.emit("message", text=clip(held.strip(), 2000))
            held = None

        for chunk in chunks:
            role, kind, fmt = chunk.get("role"), chunk.get("type"), chunk.get("format")
            if role == "assistant" and kind == "message":
                if chunk.get("start"):
                    prose = ""
                elif chunk.get("end"):
                    held = prose
                else:
                    prose += str(chunk.get("content", ""))
            elif role == "assistant" and kind == "code":
                if chunk.get("start"):
                    flush_held_as_message()
                    code, language = "", str(fmt or "python")
                elif not chunk.get("end"):
                    code += str(chunk.get("content", ""))
            elif kind == "confirmation":
                payload = chunk.get("content") or {}
                language = str(payload.get("format") or language)
                code = str(payload.get("content") or code).strip("\n")
                flush_held_as_message()
                prompt = f"Run this {language} code?\n\n{clip(code, 1500)}"
                if self.ask("approval", prompt, ["approve", "reject"]) != "approve":
                    oi.messages.append({"role": "user", "type": "message", "content": DECLINED})
                    self.public_state["declined"] += 1
                    chunks.close()  # what the terminal UI does: stop here, nothing runs
                    return "final", {
                        "text": f"Stopped: the user declined to run the proposed {language} code."
                    }
                call_id = self._start_call(language, code)
            elif role == "computer" and kind == "console":
                if chunk.get("start"):
                    console = ""
                    if call_id is None:  # auto_run: no confirmation chunk preceded the execution
                        flush_held_as_message()
                        call_id = self._start_call(language, code.strip("\n"))
                elif chunk.get("end"):
                    if call_id is not None:
                        self._finish_call(call_id, language, console)
                        call_id = None
                        blocks += 1
                        if blocks >= self.max_blocks:
                            chunks.close()
                            return "error", {
                                "message": f"loop guard: {blocks} code blocks without a final answer"
                            }
                elif fmt == "output":
                    console += str(chunk.get("content", ""))
        if call_id is not None:  # the stream ended mid-execution; close the pair
            self._finish_call(call_id, language, console)
        text = (held or prose or "").strip() or "Done."
        return "final", {"text": clip(text, 4000)}

    def _start_call(self, language: str, code: str) -> str:
        call_id = f"code-{self.public_state['code_blocks_run'] + 1}"
        self.emit(
            "tool_call",
            name="run_code",
            args={"language": language, "code": clip(code, 4000)},
            call_id=call_id,
        )
        return call_id

    def _finish_call(self, call_id: str, language: str, output: str) -> None:
        self.public_state["code_blocks_run"] += 1
        if language not in self.public_state["languages"]:
            self.public_state["languages"] = sorted([*self.public_state["languages"], language])
        status = "error" if "Traceback (most recent call last)" in output else "ok"
        self.emit(
            "tool_result",
            name="run_code",
            status=status,
            output={"language": language, "output": clip(output.strip(), 2000)},
            call_id=call_id,
        )


def make_agent(model_name: str | None = None) -> InMemoryAgent:
    """The in-process `Agent`; the model comes from `$OPEN_INTERPRETER_MODEL` (no key needed to import)."""
    name = model_name or model_from_env(MODEL_ENV, DEFAULT_MODEL)
    identity = {"name": "open-interpreter", "version": _version(), "model": name}
    return InMemoryAgent(lambda task, context: OpenInterpreterRun(task, context, name), identity=identity)


agent = make_agent()
