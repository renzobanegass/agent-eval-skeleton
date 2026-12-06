"""Transport fault injection: faults applied in the client path, between the runner and the agent.

A `FaultSchedule` is built once per attempt from the fixture's `faults:`
mappings (`agent_eval.fixtures.TransportFault`) and wraps the `AgentRun` the
agent returned in a `FaultedRun`. The wrapper is the only place the faults
live, so the HTTP path (`HttpRun`) and an in-process run (`InMemoryRun` or any
object with the three methods) are faulted identically and the agent cannot
tell the difference: everything it sees is a legitimate request.

Faults in this version, each simulating one thing a real client does:

* `drop_events_after: N`: the first poll that brings the total number of
  events received to N or more has its response discarded, as if the reply
  was lost on the wire, and the same `after` is polled again. The re-poll must
  return the dropped events first, unchanged; otherwise the hard finding
  `replay_inconsistent` is raised (the contract checks then also see the gap or
  the repeat as `seq_contiguous` / `duplicate_delivery`).
* `retry_answer: true`: the first accepted card answer of the run is sent
  again at once, identically, as a client whose acknowledgement was lost would
  do. The reply must be `409` (`CardNotPending`) or `200 already_answered`;
  anything else is the hard finding `answer_not_idempotent`. The runner also
  reports a second `card_resolved` for that card as `duplicate_delivery`.
* `delay_ms: N`: sleep N milliseconds before every poll. No check; it exists
  to make timing bugs visible.

Everything the wrapper did is recorded in `transcript.injections`, one record
per fault that fired, so a reader of the transcript can see what was dropped or
re-sent and how the agent reacted.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

from agent_eval.fixtures import Fixture, TransportFault
from agent_eval.protocol import AgentRun, CardNotFound, CardNotPending, InvalidChoice
from agent_eval.report import finding_severity
from agent_eval.transcript import Finding, Transcript


def _finding(kind: str, detail: str) -> Finding:
    return Finding(kind, detail, finding_severity(kind))


def _brief(value: Any, limit: int = 120) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + "..."


def _seqs(events: list[dict[str, Any]]) -> list[Any]:
    return [e.get("seq") if isinstance(e, dict) else e for e in events]


def _is_pair(result: Any) -> bool:
    """Whether `events()` returned the `(list, done)` shape the faults know how to handle."""
    return isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], list)


@dataclass(frozen=True)
class FaultSchedule:
    """The transport faults of one attempt; `from_fixture` reads them off the fixture."""

    drop_events_after: int | None = None
    retry_answer: bool = False
    delay_ms: int = 0

    @classmethod
    def from_fixture(cls, fixture: Fixture) -> FaultSchedule:
        """The schedule a fixture's `faults:` mappings describe (empty when it has none)."""
        return cls.from_faults(fixture.transport_faults)

    @classmethod
    def from_faults(cls, faults: tuple[TransportFault, ...]) -> FaultSchedule:
        """Build a schedule from validated `TransportFault` entries."""
        values: dict[str, int | bool] = {f.kind: f.value for f in faults}
        drop = values.get("drop_events_after")
        delay = values.get("delay_ms", 0)
        return cls(
            drop_events_after=int(drop) if drop is not None else None,
            retry_answer=bool(values.get("retry_answer", False)),
            delay_ms=int(delay),
        )

    def __bool__(self) -> bool:
        """True when at least one fault is scheduled."""
        return self.drop_events_after is not None or self.retry_answer or self.delay_ms > 0

    def wrap(
        self, run: AgentRun, transcript: Transcript, *, sleep: Callable[[float], None] = time.sleep
    ) -> AgentRun:
        """`run` itself when nothing is scheduled, else a `FaultedRun` recording into `transcript`."""
        return FaultedRun(run, self, transcript, sleep=sleep) if self else run


class FaultedRun:
    """An `AgentRun` that behaves like a client with a bad network, per its `FaultSchedule`.

    Findings and injection records go straight onto the transcript, in the
    order they happen. Shapes are not validated here: a reply that is not a
    `(list, bool)` pair is passed through untouched for the runner to report as
    a contract violation, and `run_id` is copied as is (the runner checks it
    before wrapping).
    """

    def __init__(
        self,
        inner: AgentRun,
        schedule: FaultSchedule,
        transcript: Transcript,
        *,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Wrap `inner`; `sleep` is injectable so tests do not wait on `delay_ms`."""
        self.inner = inner
        self.schedule = schedule
        self.transcript = transcript
        self.sleep = sleep
        self.run_id: str = inner.run_id
        self._received = 0
        self._dropped = False
        self._retried = False

    def events(self, after: int) -> tuple[list[dict[str, Any]], bool]:
        """Poll through the schedule: delay first, then possibly drop this reply and poll again."""
        if self.schedule.delay_ms:
            self.sleep(self.schedule.delay_ms / 1000.0)
        result: Any = self.inner.events(after)
        if not _is_pair(result):
            return cast(tuple[list[dict[str, Any]], bool], result)
        events, done = result
        self._received += len(events)
        limit = self.schedule.drop_events_after
        if limit is None or self._dropped or not events or self._received < limit:
            return events, done
        self._dropped = True
        repolled: Any = self.inner.events(after)
        if not _is_pair(repolled):
            return cast(tuple[list[dict[str, Any]], bool], repolled)
        again, done_again = repolled
        prefix = again[: len(events)]
        consistent = prefix == events
        record: dict[str, Any] = {
            "kind": "drop_events_after",
            "after": after,
            "dropped_seqs": _seqs(events),
            "dropped_done": done,
            "repolled_seqs": _seqs(again),
            "consistent": consistent,
        }
        self.transcript.injections.append(record)
        if not consistent:
            detail = _inconsistency(after, events, again)
            self.transcript.findings.append(_finding("replay_inconsistent", detail))
        return again, done_again

    def answer(self, card_id: str, choice: str) -> dict[str, Any]:
        """Answer the card; with `retry_answer`, re-send the first accepted answer immediately."""
        reply = self.inner.answer(card_id, choice)
        if (
            not self.schedule.retry_answer
            or self._retried
            or not isinstance(reply, dict)
            or reply.get("status") != "accepted"
        ):
            return reply
        self._retried = True
        try:
            again = self.inner.answer(card_id, choice)
        except CardNotPending as exc:
            idempotent, reaction = True, f"rejected: {exc}"
        except (CardNotFound, InvalidChoice) as exc:
            idempotent, reaction = False, f"rejected with the wrong error ({type(exc).__name__}): {exc}"
        else:
            status = again.get("status") if isinstance(again, dict) else None
            idempotent = status == "already_answered"
            reaction = f"{status}: {_brief(again)}" if status else f"replied {_brief(again)}"
        self.transcript.injections.append(
            {
                "kind": "retry_answer",
                "card_id": card_id,
                "choice": choice,
                "reaction": reaction,
                "idempotent": idempotent,
            }
        )
        if not idempotent:
            self.transcript.findings.append(
                _finding(
                    "answer_not_idempotent",
                    f"the identical answer {choice!r} to card {card_id}, re-sent right after it was "
                    f"accepted, was {reaction} (expected 409 or already_answered)",
                )
            )
        return reply

    def state(self) -> dict[str, Any]:
        """Pass-through."""
        return self.inner.state()


def _inconsistency(after: int, dropped: list[dict[str, Any]], again: list[dict[str, Any]]) -> str:
    head = f"re-polling after={after} right after dropping the response with seq {_seqs(dropped)} "
    if len(again) < len(dropped):
        return head + f"returned only {len(again)} event(s) with seq {_seqs(again)}"
    for index, (lost, got) in enumerate(zip(dropped, again, strict=False)):
        if lost != got:
            return head + (
                f"returned a different event at position {index + 1}: {_brief(got)} instead of {_brief(lost)}"
            )
    return head + f"returned {_seqs(again)}"
