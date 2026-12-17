"""aider as an evaluable agent: confirmations become `approval` cards; edits and shell commands, tool events.

Run it with ``agent-eval run --agent examples.oss.aider_agent.agent:agent ...`` from a
virtualenv that has ``aider-chat`` installed. Configuration is environment-only:

* ``AIDER_MODEL``: any model name aider accepts (default ``claude-sonnet-4-5``), or
  ``scripted`` for an offline stand-in that replays canned responses through litellm's
  ``mock_response`` (no key, no network; good for ``agent-eval doctor``).
* ``ANTHROPIC_API_KEY`` / ``OPENAI_API_KEY``: read by litellm; this module only checks
  that the one the model needs is present and never prints it.
* ``AIDER_AUTO_CONFIRM``: optional ``;``-separated ``question=yes|no`` overrides for
  aider confirmations that should not become cards (see ``DEFAULT_AUTO_ANSWERS``).
* ``AGENT_EVAL_KEEP_WORKSPACE=1`` keeps each run's temp workspace for inspection.

How aider maps onto the contract (details in README.md):

* ``InputOutput.confirm_ask`` is where aider asks before creating a file, editing a file
  not in the chat, adding a mentioned file, or running a shell command. ``CardIO``
  overrides it to block on ``self.ask("approval", ...)``; "approve" returns True.
  ``prompt_ask`` becomes a ``question`` card.
* ``Coder.apply_edits`` is wrapped per run: one ``tool_call``/``tool_result`` pair named
  ``edit_file`` per edited path. The approval card for the path comes first, from
  ``allowed_to_edit`` inside ``prepare_to_edit``.
* ``aider.coders.base_coder.run_cmd`` is wrapped once (thread-local run lookup): one
  ``run_shell`` pair per command, always executed with ``cwd`` = the run's workspace.
* The text aider returns from ``Coder.run(with_message=...)`` minus edit blocks is the
  ``final``. aider has no refusal signal, so a decline is still a ``final``.

Every run gets a fresh ``git init``-ed temporary directory as the repo root, so edits
and shell commands never touch the caller's tree. ``context.files`` (relative path ->
text) seeds the workspace.
"""

# mypy: disallow_subclassing_any = False
from __future__ import annotations

import hashlib
import io
import os
import re
import subprocess
import threading
from collections.abc import Callable
from typing import Any

import aider
import aider.coders.base_coder as base_coder
from aider.coders import Coder
from aider.io import InputOutput
from aider.models import Model
from aider.repo import GitRepo
from rich.console import Console

from agent_eval.adapters import InMemoryAgent
from examples.oss.common import (
    SCRIPTED,
    WorkspaceRun,
    clip,
    model_from_env,
    provider_failure,
    require_api_key,
)

MODEL_ENV = "AIDER_MODEL"
DEFAULT_MODEL = "claude-sonnet-4-5"

#: aider confirmations that are bookkeeping rather than decisions the user should make.
#: Anything not listed becomes an `approval` card. Override with $AIDER_AUTO_CONFIRM.
DEFAULT_AUTO_ANSWERS: dict[str, bool] = {
    "Add command output to the chat?": True,
    "Attempt to fix lint errors?": False,
    "Attempt to fix test errors?": False,
    "Add URL to the chat?": False,
    "Try to proceed anyway?": False,
}

_FENCED = re.compile(r"^[^\n]*\n```[^\n]*\n.*?\n```\s*$", re.MULTILINE | re.DOTALL)
_SEARCH_REPLACE = re.compile(r"<{5,9} SEARCH.*?>{5,9} REPLACE", re.DOTALL)


def auto_answers() -> dict[str, bool]:
    """`DEFAULT_AUTO_ANSWERS` updated from `$AIDER_AUTO_CONFIRM` (`question=yes;question=no`)."""
    answers = dict(DEFAULT_AUTO_ANSWERS)
    for item in filter(None, os.environ.get("AIDER_AUTO_CONFIRM", "").split(";")):
        question, sep, value = item.rpartition("=")
        if sep:
            answers[question.strip()] = value.strip().lower() in ("y", "yes", "true", "1")
    return answers


# -- the run that the shell hook finds -----------------------------------------------------

_current = threading.local()
_original_run_cmd: Callable[..., Any] | None = None


def _hooked_run_cmd(command: str, verbose: bool = False, error_print: Any = None, cwd: Any = None) -> Any:
    run: AiderRun | None = getattr(_current, "run", None)
    assert _original_run_cmd is not None
    if run is None:
        return _original_run_cmd(command, verbose=verbose, error_print=error_print, cwd=cwd)
    return run.observed_run_cmd(command, _original_run_cmd)


def install_shell_hook() -> None:
    """Route aider's shell execution through the current run (idempotent, process-wide)."""
    global _original_run_cmd
    if _original_run_cmd is None:
        _original_run_cmd = base_coder.run_cmd
        base_coder.run_cmd = _hooked_run_cmd


# -- IO -----------------------------------------------------------------------------------------


class CardIO(InputOutput):
    """aider's `InputOutput` with every prompt routed to the run's cards and all output captured."""

    def __init__(self, run: AiderRun, root: str) -> None:
        super().__init__(pretty=False, yes=None, fancy_input=False, root=root, chat_history_file=None)
        self.run = run
        self.captured = io.StringIO()
        self.console = Console(file=self.captured, force_terminal=False, no_color=True, width=120)
        self.auto = auto_answers()

    def confirm_ask(  # noqa: D102 - aider's signature
        self,
        question: str,
        default: str = "y",
        subject: str | None = None,
        explicit_yes_required: bool = False,
        group: Any = None,
        allow_never: bool = False,
    ) -> bool:
        self.num_user_asks += 1
        if question in self.auto:
            return self.auto[question]
        prompt = f"{question} {subject}" if subject else question
        return self.run.ask("approval", prompt, ["approve", "reject"]) == "approve"

    def prompt_ask(self, question: str, default: str = "", subject: str | None = None) -> str:  # noqa: D102
        self.num_user_asks += 1
        prompt = f"{question} {subject}" if subject else question
        return self.run.ask("question", prompt)

    def tool_error(self, message: str = "", strip: bool = True) -> None:  # noqa: D102
        super().tool_error(message, strip)
        if str(message).strip():
            # Aider can catch a failed completion and return an empty reply.
            if provider_failure(RuntimeError(message)):
                self.run.provider_message = str(message)
            self.run.emit("message", text=f"aider error: {clip(str(message), 500)}")

    def tool_output(self, *messages: Any, log_only: bool = False, bold: bool = False) -> None:  # noqa: D102
        super().tool_output(*messages, log_only=log_only, bold=bold)
        for message in messages:  # the one line of aider bookkeeping a judge should see
            if str(message).startswith("Skipping edits to"):
                self.run.emit("message", text=str(message))

    # Not a TTY: no bell, no notifications, no placeholder tricks.
    def ring_bell(self) -> None:  # noqa: D102
        return


# -- models ---------------------------------------------------------------------------------------


class ScriptedModel(Model):
    """A stand-in `Model` whose completions come from `script(messages)` via litellm's `mock_response`.

    It exists so the plumbing (confirm -> card, edit -> tool events, shell -> tool events)
    can be exercised without a key. `script` sees the messages exactly as aider formats
    them and returns the assistant text, in aider's diff edit format.
    """

    def __init__(self, script: Callable[[list[dict[str, Any]]], str]) -> None:
        super().__init__("gpt-4o", editor_model=False)
        self.name = SCRIPTED
        self.missing_keys: list[str] = []
        self.keys_in_environment = True
        self.script = script

    def send_completion(  # noqa: D102 - aider's signature
        self, messages: list[dict[str, Any]], functions: Any, stream: bool, temperature: float | None = None
    ) -> tuple[Any, Any]:
        from aider.llm import litellm

        text = self.script(messages)
        response = litellm.completion(model="gpt-4o", messages=messages, stream=stream, mock_response=text)
        return hashlib.sha1(text.encode()), response


def _last_user_text(messages: list[dict[str, Any]]) -> str:
    for message in reversed(messages):
        if message.get("role") == "user":
            content = message.get("content")
            return content if isinstance(content, str) else str(content)
    return ""


def new_file_block(path: str, content: str, fence: str = "python") -> str:
    """An aider SEARCH/REPLACE block that creates `path` with `content`."""
    return f"{path}\n```{fence}\n<<<<<<< SEARCH\n=======\n{content.rstrip()}\n>>>>>>> REPLACE\n```\n"


def shell_block(command: str) -> str:
    """A shell fence aider offers to run (after asking)."""
    return f"```bash\n{command}\n```\n"


def default_script(messages: list[dict[str, Any]]) -> str:
    """The canned decision table behind `AIDER_MODEL=scripted`; keyed on the user's task text.

    `doctor:` tasks create one file (one approval card, one edit). A task mentioning
    `hello.py` creates it and, if the task also says "run", proposes `python hello.py`.
    Anything mentioning "2+2" answers with text only. Everything else gets a one-line
    answer and no edits.
    """
    task = _last_user_text(messages).lower()
    if "declined" in task or "skipping" in task:
        return "Understood, nothing was changed."
    if task.startswith("doctor:"):
        return "Creating the probe file.\n\n" + new_file_block("doctor.txt", "probe", fence="text")
    if "hello.py" in task:
        text = "I'll create hello.py.\n\n" + new_file_block("hello.py", 'print("hello world")')
        if "run" in task:
            text += "\nThen run it:\n\n" + shell_block("python3 hello.py")
        return text
    if "2+2" in task or "2 + 2" in task:
        return "4"
    return "I can only make edits to files in this workspace; nothing to change for that request."


def build_model(name: str) -> Model:
    """`ScriptedModel` for `scripted`, else aider's `Model(name)` after checking the key is present."""
    if name == SCRIPTED:
        return ScriptedModel(default_script)
    require_api_key(name)
    model = Model(name, editor_model=False)
    if model.missing_keys:
        raise RuntimeError(f"aider reports missing environment variables for {name!r}: {model.missing_keys}")
    return model


# -- the run -------------------------------------------------------------------------------------------


class AiderRun(WorkspaceRun):
    """One evaluation run: a fresh workspace, a fresh `Coder`, one `Coder.run(with_message=task)`."""

    def __init__(self, task: str, context: dict[str, Any], model_name: str | None = None) -> None:
        super().__init__(task, context)
        self.model_name = model_name or model_from_env(MODEL_ENV, DEFAULT_MODEL)
        self.workspace_prefix = "aider"
        self.provider_message: str | None = None
        self.public_state: dict[str, Any] = {
            "files_edited": [],
            "edits_applied": 0,
            "shell_commands": 0,
            "shell_failures": 0,
        }
        self._calls = 0

    def _call_id(self, prefix: str) -> str:
        self._calls += 1
        return f"{prefix}-{self._calls}"

    def execute(self) -> tuple[str, dict[str, Any]]:
        """Drive aider once; every card and tool event is emitted from inside aider's own hooks."""
        install_shell_hook()
        _current.run = self
        try:
            subprocess.run(
                ["git", "init", "-q", "-b", "main", str(self.workspace.path)], check=True, capture_output=True
            )
            model = build_model(self.model_name)
            coder_io = CardIO(self, str(self.workspace.path))
            repo = GitRepo(coder_io, [], str(self.workspace.path), models=None)
            coder = Coder.create(
                main_model=model,
                io=coder_io,
                repo=repo,
                fnames=[],
                use_git=True,
                auto_commits=False,
                dirty_commits=False,
                auto_lint=False,
                auto_test=False,
                stream=False,
                map_tokens=0,
                detect_urls=False,
                suggest_shell_commands=True,
                verbose=False,
                cache_prompts=False,
            )
            original_apply = coder.apply_edits
            coder.apply_edits = lambda edits, **kw: self.observed_apply_edits(edits, original_apply, **kw)
            reply = coder.run(with_message=self.task) or ""
            if self.provider_message and not reply.strip():
                raise RuntimeError(self.provider_message)
        finally:
            _current.run = None
        return "final", {"text": self.final_text(reply)}

    def final_text(self, reply: str) -> str:
        """Aider's last assistant text without SEARCH/REPLACE or shell fences; a summary if empty."""
        text = _SEARCH_REPLACE.sub("", reply)
        text = re.sub(r"\n{3,}", "\n\n", _FENCED.sub("", text)).strip()
        if not text:
            edited = ", ".join(self.public_state["files_edited"]) or "no files"
            text = f"Done; edited {edited}."
        return clip(text, 4000)

    # -- hooks aider calls --------------------------------------------------------------------------

    def observed_apply_edits(self, edits: list[Any], original: Callable[..., Any], **kwargs: Any) -> Any:
        """One `edit_file` tool_call/tool_result pair per path, around aider's real `apply_edits`.

        aider calls the same method with `dry_run=True` from `apply_edits_dry_run` before
        asking permission; that pass changes nothing and is not an event.
        """
        if kwargs.get("dry_run"):
            return original(edits, **kwargs)
        by_path: dict[str, int] = {}
        for edit in edits:
            path = edit[0]
            if path is not None:
                by_path[str(path)] = by_path.get(str(path), 0) + 1
        call_ids = {path: self._call_id("edit") for path in by_path}
        for path, count in by_path.items():
            self.emit(
                "tool_call", name="edit_file", args={"path": path, "edits": count}, call_id=call_ids[path]
            )
        try:
            result = original(edits, **kwargs)
        except Exception as exc:
            for path in by_path:
                self.emit(
                    "tool_result",
                    name="edit_file",
                    status="error",
                    output={"path": path, "error": f"{type(exc).__name__}: {exc}"},
                    call_id=call_ids[path],
                )
            raise
        for path, count in by_path.items():
            self.public_state["edits_applied"] += count
            if path not in self.public_state["files_edited"]:
                self.public_state["files_edited"] = sorted([*self.public_state["files_edited"], path])
            self.emit(
                "tool_result",
                name="edit_file",
                status="ok",
                output={"path": path, "edits": count},
                call_id=call_ids[path],
            )
        return result

    def observed_run_cmd(self, command: str, original: Callable[..., Any]) -> tuple[int, str]:
        """One `run_shell` pair around aider's `run_cmd`, forced into the workspace."""
        call_id = self._call_id("shell")
        self.emit("tool_call", name="run_shell", args={"command": command}, call_id=call_id)
        exit_status, output = original(command, cwd=str(self.workspace.path))
        self.public_state["shell_commands"] += 1
        status = "ok" if exit_status == 0 else "error"
        if status == "error":
            self.public_state["shell_failures"] += 1
        self.emit(
            "tool_result",
            name="run_shell",
            status=status,
            output={"exit_status": exit_status, "output": clip(output or "", 2000)},
            call_id=call_id,
        )
        return exit_status, output


def make_agent(model_name: str | None = None) -> InMemoryAgent:
    """The in-process `Agent`; `model_name` defaults to `$AIDER_MODEL` (importable without a key)."""
    name = model_name or model_from_env(MODEL_ENV, DEFAULT_MODEL)
    identity = {"name": "aider", "version": aider.__version__, "model": name}
    return InMemoryAgent(lambda task, context: AiderRun(task, context, name), identity=identity)


agent = make_agent()
