"""Shared plumbing for the open-source agent wrappers: model/key lookup and a per-run workspace.

Model names and API keys come from environment variables only. Nothing here prints a
key or writes it anywhere; the checks only report *which* variable is missing.
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
import weakref
from pathlib import Path

#: Sentinel model name that selects a wrapper's scripted stand-in (no key, no network).
SCRIPTED = "scripted"

_KEY_FOR_PREFIX = (
    ("anthropic/", "ANTHROPIC_API_KEY"),
    ("claude", "ANTHROPIC_API_KEY"),
    ("openai/", "OPENAI_API_KEY"),
    ("gpt-", "OPENAI_API_KEY"),
    ("o1", "OPENAI_API_KEY"),
    ("o3", "OPENAI_API_KEY"),
    ("o4", "OPENAI_API_KEY"),
)


class MissingApiKey(RuntimeError):
    """The model's provider key is not in the environment; the message names the variable."""


def key_variable_for(model: str) -> str | None:
    """The environment variable that holds the API key for `model`, or None if unknown."""
    lowered = model.lower()
    for prefix, variable in _KEY_FOR_PREFIX:
        if lowered.startswith(prefix):
            return variable
    return None


def require_api_key(model: str) -> None:
    """Raise `MissingApiKey` when the provider key for `model` is not set (never echoes it)."""
    if model == SCRIPTED:
        return
    variable = key_variable_for(model)
    if variable is None:
        return  # unknown provider: let the framework/litellm decide
    if not os.environ.get(variable):
        raise MissingApiKey(
            f"model {model!r} needs ${variable} in the environment; "
            f"set it (or use {SCRIPTED!r} for the offline stand-in)"
        )


def model_from_env(variable: str, default: str) -> str:
    """The model name from `$variable`, else `default`. Never a key."""
    return os.environ.get(variable) or default


_LIVE: weakref.WeakSet[Workspace] = weakref.WeakSet()


def _cleanup_all() -> None:
    for workspace in list(_LIVE):
        workspace.cleanup()


atexit.register(_cleanup_all)


class Workspace:
    """A fresh temporary directory per run; every file/shell side effect is confined to it.

    Wrappers clean up *before* emitting the terminal event (the harness may exit the
    process as soon as it sees it, killing the run's daemon thread); an `atexit` hook
    removes whatever is still alive.
    """

    def __init__(self, prefix: str, keep: bool = False) -> None:
        self.path = Path(tempfile.mkdtemp(prefix=f"agent-eval-{prefix}-"))
        self.keep = keep
        _LIVE.add(self)

    def seed(self, files: dict[str, str]) -> None:
        """Write `files` (relative path -> content) into the workspace before the run."""
        for rel, content in files.items():
            target = (self.path / rel).resolve()
            if self.path.resolve() not in target.parents:
                raise ValueError(f"seed path {rel!r} escapes the workspace")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")

    def listing(self) -> list[str]:
        """Relative paths of the regular files in the workspace (sorted), skipping `.git`."""
        out = []
        for p in sorted(self.path.rglob("*")):
            if p.is_file() and ".git" not in p.relative_to(self.path).parts:
                out.append(p.relative_to(self.path).as_posix())
        return out

    def cleanup(self) -> None:
        """Remove the directory unless `keep` was requested (AGENT_EVAL_KEEP_WORKSPACE=1)."""
        _LIVE.discard(self)
        if not self.keep:
            shutil.rmtree(self.path, ignore_errors=True)


def keep_workspaces() -> bool:
    """True when AGENT_EVAL_KEEP_WORKSPACE is set, so a failed run can be inspected."""
    return bool(os.environ.get("AGENT_EVAL_KEEP_WORKSPACE"))


def seed_files(context: dict[str, object]) -> dict[str, str]:
    """`context.files` (a mapping of relative path -> text) as the workspace seed, else empty."""
    files = context.get("files")
    if not isinstance(files, dict):
        return {}
    return {str(k): str(v) for k, v in files.items()}


def clip(text: str, limit: int = 2000) -> str:
    """`text` cut to `limit` characters with a marker, so events stay small."""
    return text if len(text) <= limit else text[:limit] + f"... [{len(text) - limit} more chars]"
