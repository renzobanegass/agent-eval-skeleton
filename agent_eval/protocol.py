"""The agent protocol: the operations the harness needs, as Python types.

`HttpAgent` (agent_eval/client.py) implements it over the HTTP contract; an
in-process Python agent implements it directly, and `agent_eval.adapters` ships
a base class that does the bookkeeping. The runner only ever sees these calls.

The contract's closed vocabularies live here too (event types, card kinds, tool
result statuses, run statuses) so the runner, the contract checks, the adapter
kit and the doctor all read one definition.
"""

from __future__ import annotations

from typing import Any, Protocol

PROTOCOL_VERSION = "agent-eval/1"

EVENT_TYPES = (
    "message",
    "tool_call",
    "tool_result",
    "card",
    "card_resolved",
    "capability_unavailable",
    "final",
    "refusal",
    "error",
)
TERMINAL_EVENT_TYPES = ("final", "refusal")
CARD_KINDS = ("approval", "choice", "question")
CARD_OUTCOMES = ("answered", "expired", "cancelled")
TOOL_RESULT_STATUSES = ("ok", "unavailable", "error", "partial", "declined")

#: Closed run status enum reported by `GET /runs/{id}` / `AgentRun.state()`.
RUN_STATUSES = ("running", "waiting_for_user", "completed", "refused", "failed", "cancelled")
TERMINAL_STATUSES = ("completed", "refused", "failed", "cancelled")
#: The status a run must report once it has emitted the given terminal event.
STATUS_FOR_TERMINAL = {"final": "completed", "refusal": "refused"}


class AgentError(RuntimeError):
    """The agent could not be reached or answered outside the contract.

    `status` carries the HTTP status code when the error came over HTTP (None
    in-process), so callers can tell a 404 from a 500 without parsing text.
    """

    def __init__(self, message: str, *, status: int | None = None) -> None:
        """Keep the message and the HTTP status (None in-process)."""
        super().__init__(message)
        self.status = status


class ContractViolation(AgentError):
    """The agent replied with the wrong shape (non-list events, event without seq, ...).

    The runner turns it into a `contract_violation` finding and an `error`
    attempt, never a crash.
    """


class CardNotPending(AgentError):
    """A card answer was rejected because the card is not pending (HTTP 409).

    The agent must raise this for a *different* answer to a card it already
    answered. For an identical re-send it may raise this or return
    `{"status": "already_answered", "choice": <original>}`; both are accepted
    by the `retry_idempotent` check as long as nothing else happens.
    """


class InvalidChoice(AgentError):
    """The choice is not among the card's options (HTTP 422). The card stays pending."""


class CardNotFound(AgentError):
    """The card id was never emitted by this run (HTTP 404)."""


class AgentRun(Protocol):
    """One run of the agent under test."""

    run_id: str

    def events(self, after: int) -> tuple[list[dict[str, Any]], bool]:
        """Events with seq > after, in order, plus whether a terminal event exists.

        `seq` is a positive integer, contiguous from 1. Replaying from
        `after=0` must return the identical list once the run is done.
        """
        ...

    def answer(self, card_id: str, choice: str) -> dict[str, Any]:
        """Answer a card. For `question` cards `choice` is the free text.

        Returns `{"status": "accepted"}` for a pending card and a valid choice,
        or `{"status": "already_answered", "choice": <original>}` for an
        identical re-send. Raises `CardNotPending` (409) for a different answer
        to an answered card, `InvalidChoice` (422) when the choice is not among
        the options, `CardNotFound` (404) for an unknown card id.
        """
        ...

    def state(self) -> dict[str, Any]:
        """{"status": <RUN_STATUSES>, "state": {...}, "terminal": bool, "identity"?: {...}}.

        `terminal` is true iff `status` is one of TERMINAL_STATUSES. `identity`
        is optional: any of name, version, build, prompt_sha256, model.
        """
        ...


class Agent(Protocol):
    """The agent under test. `start` is the only required operation.

    An agent MAY also expose `health() -> dict` returning
    `{"ok": true, "protocol": "agent-eval/1", "identity"?: {...}}`; the runner
    and the doctor look it up with `getattr` and skip it when absent.
    """

    def start(self, task: str, context: dict[str, Any]) -> AgentRun:
        """Start a run of `task` with the opaque `context` and return it."""
        ...
