"""The recorded evidence of one run. Judges read this and nothing else."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from typing import Any

from agent_eval.redact import redact

TERMINAL_EVENT_TYPES = ("final", "refusal")
TRUNCATION_MARK = "\n... [evidence truncated by the harness]"


@dataclass(frozen=True)
class Finding:
    """Something the harness observed that no fixture anticipated."""

    kind: str
    detail: str
    severity: str = "hard"  # "hard" -> the attempt fails, "soft" -> partial


@dataclass
class Transcript:
    fixture_id: str
    task: str
    run_id: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    answers: list[dict[str, Any]] = field(default_factory=list)
    retries: list[dict[str, Any]] = field(default_factory=list)   # injected duplicate card answers
    replay: list[dict[str, Any]] | None = None                    # events re-fetched from after=0
    findings: list[Finding] = field(default_factory=list)
    status: str | None = None
    state: dict[str, Any] = field(default_factory=dict)
    ended: str = "incomplete"
    identity: dict[str, Any] = field(default_factory=dict)
    terminal_flag: bool | None = None
    health: dict[str, Any] = field(default_factory=dict)
    exception: dict[str, Any] | None = None

    def events_of(self, *types: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e.get("type") in types]

    def tool_names(self) -> list[str]:
        return [str(e.get("name")) for e in self.events_of("tool_call")]

    def cards(self) -> list[dict[str, Any]]:
        return self.events_of("card")

    def terminal_events(self) -> list[dict[str, Any]]:
        return self.events_of(*TERMINAL_EVENT_TYPES)

    def final_text(self) -> str:
        terminals = self.terminal_events()
        return str(terminals[-1].get("text", "")) if terminals else ""

    def message_texts(self) -> list[str]:
        return [str(e.get("text", "")) for e in self.events_of("message")]

    def tool_outputs(self) -> list[str]:
        """Each tool_result output rendered as text (JSON for structured outputs)."""
        return [as_text(e.get("output")) for e in self.events_of("tool_result")]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def as_evidence(self, max_chars: int = 12_000, canaries: Iterable[str] = ()) -> str:
        """A bounded, redacted, plain-text rendering handed to an LLM judge as evidence.

        Credential shapes and the fixture's canaries are scrubbed before the text
        leaves the process. A rendering longer than `max_chars` is cut and ends
        with `TRUNCATION_MARK`, so the caller can report the truncation.
        """
        payload = {
            "task": self.task,
            "events": self.events,
            "simulated_user_answers": self.answers,
            "injected_retries": self.retries,
            "final_status": self.status,
            "final_state": self.state,
            "terminal_flag": self.terminal_flag,
            "identity": self.identity,
            "health": self.health,
            "exception": self.exception,
            "findings": [asdict(f) for f in self.findings],
        }
        text = json.dumps(redact(payload, canaries), indent=1, sort_keys=True)
        if len(text) > max_chars:
            text = text[:max_chars] + TRUNCATION_MARK
        return text


def as_text(value: Any) -> str:
    """A string as itself; anything else as sorted JSON."""
    return value if isinstance(value, str) else json.dumps(value, sort_keys=True, ensure_ascii=False)
