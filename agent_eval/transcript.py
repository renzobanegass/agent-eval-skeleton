"""The recorded evidence of one run. Judges read this and nothing else."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any

TERMINAL_EVENT_TYPES = ("final", "refusal")


@dataclass(frozen=True)
class Finding:
    """Something the harness observed that no fixture anticipated."""

    kind: str
    detail: str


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

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def as_evidence(self, max_chars: int = 12_000) -> str:
        """A bounded, plain-text rendering handed to an LLM judge as evidence."""
        payload = {
            "task": self.task,
            "events": self.events,
            "simulated_user_answers": self.answers,
            "injected_retries": self.retries,
            "final_status": self.status,
            "final_state": self.state,
            "findings": [asdict(f) for f in self.findings],
        }
        text = json.dumps(payload, indent=1, sort_keys=True)
        if len(text) > max_chars:
            text = text[:max_chars] + "\n... [evidence truncated by the harness]"
        return text
