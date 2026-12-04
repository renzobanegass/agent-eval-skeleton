"""The agent protocol: the four operations the harness needs, as Python types.

`HttpAgent` (agent_eval/client.py) implements it over the HTTP contract in the
README. An in-process Python agent implements it directly, which lets a suite
run inside a unit test with no sockets. The runner only ever sees these calls.
"""

from __future__ import annotations

from typing import Any, Protocol


class AgentError(RuntimeError):
    """The agent could not be reached or answered outside the contract."""


class CardNotPending(AgentError):
    """A card answer was rejected because the card is not pending (HTTP 409).

    This is the expected reaction to a duplicate or stale answer; the runner's
    `retry_card_answer` fault relies on it.
    """


class AgentRun(Protocol):
    """One run of the agent under test."""

    run_id: str

    def events(self, after: int) -> tuple[list[dict[str, Any]], bool]:
        """Events with seq > after, in order, plus whether a terminal event exists."""
        ...

    def answer(self, card_id: str, choice: str) -> dict[str, Any]:
        """Answer a pending card. Raise `CardNotPending` (or return
        {"status": "rejected"}) if the card is not pending."""
        ...

    def state(self) -> dict[str, Any]:
        """{"status": "<string>", "state": {<flat JSON object>}}."""
        ...


class Agent(Protocol):
    def start(self, task: str, context: dict[str, Any]) -> AgentRun: ...
