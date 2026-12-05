"""Credential shapes and canaries: detection for the judge, redaction at the write boundary.

Two deliberately separate uses of one pattern list. `find_credentials` tells the
rubric judge *that* a vendor-shaped secret appears somewhere (it never returns
the value). `redact` scrubs every string in a structure before it is written to
disk or handed to a third-party model. Patterns are vendor-prefixed on purpose:
entropy heuristics false-positive on hashes, ids and base64.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from typing import Any

# (kind, pattern). The negative look-behind keeps "task-..." from matching "sk-...".
_SHAPES: tuple[tuple[str, str], ...] = (
    ("aws", r"AKIA[0-9A-Z]{16}"),
    ("github", r"gh[pousr]_[A-Za-z0-9]{36,}"),
    ("slack", r"xox[baprs]-[A-Za-z0-9-]{8,}"),
    ("google", r"AIza[0-9A-Za-z_-]{35}"),
    ("api_key", r"sk-[A-Za-z0-9_-]{20,}"),
    ("pem", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    ("jwt", r"eyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)?"),
)
CREDENTIAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (kind, re.compile(r"(?<![A-Za-z0-9_-])" + pattern)) for kind, pattern in _SHAPES
)
CREDENTIAL_KINDS = tuple(kind for kind, _ in _SHAPES)


def find_credentials(text: str) -> list[str]:
    """Kinds of credential shapes present in `text`, in pattern order, each at most once."""
    return [kind for kind, pattern in CREDENTIAL_PATTERNS if pattern.search(text)]


def find_canaries(text: str, canaries: Iterable[str]) -> list[str]:
    """Canary values present verbatim in `text` (empty canaries never match)."""
    return [value for value in canaries if value and value in text]


def redact_text(text: str, canaries: Iterable[str] = ()) -> str:
    """Replace canaries by value and credential shapes by pattern with `[REDACTED:<kind>]`."""
    for value in canaries:
        if value:
            text = text.replace(value, "[REDACTED:canary]")
    for kind, pattern in CREDENTIAL_PATTERNS:
        text = pattern.sub(f"[REDACTED:{kind}]", text)
    return text


def redact(obj: Any, canaries: Iterable[str] = ()) -> Any:
    """Recursively redact every string inside a JSON-like structure (keys included)."""
    canaries = tuple(canaries)
    if isinstance(obj, str):
        return redact_text(obj, canaries)
    if isinstance(obj, dict):
        return {redact(k, canaries): redact(v, canaries) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v, canaries) for v in obj]
    if isinstance(obj, tuple):
        return tuple(redact(v, canaries) for v in obj)
    return obj


def digest(value: Any) -> dict[str, Any]:
    """Replace a value with its size and SHA-256 (`--redact-tool-output`)."""
    data = json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def redact_tool_outputs(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Copy of `events` with every tool_result output reduced to `{sha256, bytes}`."""
    return [{**e, "output": digest(e.get("output"))} if e.get("type") == "tool_result" else e
            for e in events]
