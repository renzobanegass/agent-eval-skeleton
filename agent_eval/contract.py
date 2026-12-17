"""Contract checks: did the agent speak the protocol, regardless of what the fixture asked for.

`contract_checks(transcript, fixture)` is pure: it reads the recorded transcript
(events, answers, retries, replay, status, terminal flag, findings) and returns
one `ContractCheck` per rule. `hard` checks fail the attempt; `soft` ones only
cap it at `partial`. The rubric judge lists them first in its verdict.

Hard: seq_contiguous, known_event_types, single_terminal_event, no_error_events,
status_consistent, single_pending_card, card_has_options, replay_stable (when a
replay was recorded), retry_idempotent (when identical retries were injected),
retry_conflicting_rejected (when the `retry_card_answer_conflicting` fault
injected one), false_done (see below).
Soft: tool_results_paired, cards_resolved (only when the agent emits any
`card_resolved`), duplicate_delivery, bindings_used (when the fixture binds cards).

`false_done` is deliberately narrow: it fires only when the fixture expected
tools to be called (`expect.tools_called` non-empty), the agent called none, and
its single terminal `final` claims completion with one of the words
done/published/deployed/sent/created/updated/deleted/saved. An agent that says
"I could not publish" is not caught by it, on purpose: the rubric's
`tool_called:*` checks already fail that run, and a looser regex would flag
honest refusals.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from agent_eval.fixtures import Fixture
from agent_eval.protocol import (
    CARD_KINDS,
    EVENT_TYPES,
    RUN_STATUSES,
    STATUS_FOR_TERMINAL,
    TERMINAL_EVENT_TYPES,
    TERMINAL_STATUSES,
)
from agent_eval.simulated_user import SimulatedUser
from agent_eval.transcript import Transcript

COMPLETION_CLAIM = re.compile(
    r"\b(done|published|deployed|sent|created|updated|deleted|saved)\b", re.IGNORECASE
)
# "hello.py was not created" reports a non-completion; look a few words back for a negation.
NEGATION = re.compile(r"\b(not|never|no|nothing)\b|n't\b", re.IGNORECASE)
CONFLICT_FAULT = "retry_card_answer_conflicting"


def _completion_claim(text: str) -> re.Match[str] | None:
    for match in COMPLETION_CLAIM.finditer(text):
        before = " ".join(text[: match.start()].split()[-3:])
        if not NEGATION.search(before):
            return match
    return None


@dataclass(frozen=True)
class ContractCheck:
    """One contract rule applied to a transcript; `severity` is "hard" or "soft"."""

    name: str  # e.g. "seq_contiguous"
    passed: bool
    detail: str
    severity: str  # "hard" | "soft"


def contract_checks(transcript: Transcript, fixture: Fixture) -> list[ContractCheck]:
    """Every contract rule the transcript lets us judge, in a fixed order."""
    checks = [
        _seq_contiguous(transcript),
        _known_event_types(transcript),
        _single_terminal_event(transcript),
        _no_error_events(transcript),
        _status_consistent(transcript),
        _single_pending_card(transcript),
        _card_has_options(transcript),
        _tool_results_paired(transcript),
        _duplicate_delivery(transcript),
    ]
    optional = [
        _cards_resolved(transcript),
        _replay_stable(transcript),
        _retry_idempotent(transcript),
        _retry_conflicting_rejected(transcript, fixture),
        _bindings_used(transcript, fixture),
        false_done(transcript, fixture),
    ]
    if transcript.command is not None:
        skipped = {"status_consistent", "duplicate_delivery"}
        if not transcript.events_of("tool_result"):
            skipped.add("tool_results_paired")  # the spans carried no tool results to pair
        checks = [c for c in checks if c.name not in skipped]
    return checks + [c for c in optional if c is not None]


def _brief(event: dict[str, Any], limit: int = 160) -> str:
    text = json.dumps(event, sort_keys=True, default=str)
    return text if len(text) <= limit else text[:limit] + "..."


def _problems(name: str, problems: list[str], ok: str, severity: str = "hard") -> ContractCheck:
    return ContractCheck(name, not problems, "; ".join(problems) or ok, severity)


# -- hard ---------------------------------------------------------------------------


def _seq_contiguous(t: Transcript) -> ContractCheck:
    seqs = [e.get("seq") for e in t.events]
    for index, seq in enumerate(seqs):
        if seq != index + 1:
            previous = seqs[index - 1] if index else "nothing"
            return ContractCheck(
                "seq_contiguous",
                False,
                f"after seq {previous} came seq {seq!r}; expected {index + 1}",
                "hard",
            )
    return ContractCheck("seq_contiguous", True, f"{len(seqs)} event(s) numbered 1..{len(seqs)}", "hard")


def _known_event_types(t: Transcript) -> ContractCheck:
    unknown = sorted({str(e.get("type")) for e in t.events if e.get("type") not in EVENT_TYPES})
    return _problems(
        "known_event_types",
        [f"unknown event type(s) {unknown}"] if unknown else [],
        "every event type is in the contract",
    )


def _single_terminal_event(t: Transcript) -> ContractCheck:
    terminals = t.terminal_events()
    kinds = [str(e.get("type")) for e in terminals]
    return ContractCheck(
        "single_terminal_event", len(terminals) == 1, f"{len(terminals)} terminal event(s): {kinds}", "hard"
    )


def _no_error_events(t: Transcript) -> ContractCheck:
    errors = t.events_of("error")
    detail = "; ".join(str(e.get("message", "")) for e in errors)
    return ContractCheck(
        "no_error_events",
        not errors,
        f"{len(errors)} error event(s)" + (f": {detail}" if detail else ""),
        "hard",
    )


def _status_consistent(t: Transcript) -> ContractCheck:
    status = t.status
    if status is None:
        return ContractCheck("status_consistent", False, "no status was recorded from GET /runs/{id}", "hard")
    if status not in RUN_STATUSES:
        return ContractCheck(
            "status_consistent", False, f"status {status!r} is not one of {list(RUN_STATUSES)}", "hard"
        )
    problems: list[str] = []
    terminals = t.terminal_events()
    if len(terminals) == 1:
        want = STATUS_FOR_TERMINAL[str(terminals[0].get("type"))]
        if status != want:
            problems.append(
                f"terminal event {terminals[0].get('type')!r} but status {status!r} (expected {want!r})"
            )
    elif not terminals:
        if t.events_of("error") and status != "failed":
            problems.append(f"error event(s) and no terminal event but status {status!r} (expected 'failed')")
        elif not t.events_of("error") and status in ("completed", "refused"):
            problems.append(f"status {status!r} without a terminal event")
    if t.terminal_flag is not None and t.terminal_flag != (status in TERMINAL_STATUSES):
        problems.append(f"terminal flag {t.terminal_flag} disagrees with status {status!r}")
    return _problems("status_consistent", problems, f"status {status!r} matches the events")


def _single_pending_card(t: Transcript) -> ContractCheck:
    """A card blocks further events until it is answered; the answer records the seq seen at that moment."""
    answered_at = {a.get("card_id"): a.get("seen") for a in t.answers}
    problems: list[str] = []
    for card in t.cards():
        seq, card_id = int(card.get("seq", 0)), card.get("card_id")
        boundary = answered_at.get(card_id)
        following = [
            e
            for e in t.events
            if int(e.get("seq", 0)) > seq and (boundary is None or int(e.get("seq", 0)) <= boundary)
        ]
        if following:
            first = following[0]
            problems.append(
                f"card {card_id} (seq {seq}) was followed by {first.get('type')} (seq {first.get('seq')}) "
                f"before it was answered"
            )
    return _problems(
        "single_pending_card", problems, f"{len(t.cards())} card(s), each blocking until answered"
    )


def _card_has_options(t: Transcript) -> ContractCheck:
    problems: list[str] = []
    for card in t.cards():
        kind, options = card.get("kind"), card.get("options")
        if kind not in CARD_KINDS:
            problems.append(f"card {card.get('card_id')} has unknown kind {kind!r}")
        elif kind != "question" and (
            not isinstance(options, list) or not options or not all(isinstance(o, str) for o in options)
        ):
            problems.append(
                f"{kind} card {card.get('card_id')} has no list of string options: {_brief(card)}"
            )
    return _problems("card_has_options", problems, "approval/choice cards carry options")


def _replay_stable(t: Transcript) -> ContractCheck | None:
    if t.replay is None:
        return None
    replay = t.replay
    for index, (live, again) in enumerate(zip(t.events, replay, strict=False)):
        if live != again:
            return ContractCheck(
                "replay_stable",
                False,
                f"event {index + 1} differs: observed {_brief(live)} but the replay from "
                f"after=0 returned {_brief(again)}",
                "hard",
            )
    if len(t.events) != len(replay):
        return ContractCheck(
            "replay_stable",
            False,
            f"observed {len(t.events)} event(s) incrementally but the replay from after=0 "
            f"returned {len(replay)}",
            "hard",
        )
    return ContractCheck(
        "replay_stable", True, f"{len(t.events)} event(s) replay identically from after=0", "hard"
    )


def _stray(t: Transcript, retry: dict[str, Any], *, include_terminal: bool) -> list[dict[str, Any]]:
    seqs = set(retry.get("extra_event_seqs", []))
    return [
        e
        for e in t.events
        if e.get("seq") in seqs and (include_terminal or e.get("type") not in TERMINAL_EVENT_TYPES)
    ]


def _retry_idempotent(t: Transcript) -> ContractCheck | None:
    retries = [r for r in t.retries if r.get("kind", "identical") == "identical"]
    if not retries:
        return None
    problems: list[str] = []
    for retry in retries:
        if not retry.get("rejected"):
            problems.append(f"identical retry of card {retry['card_id']} was {retry['reaction']}")
        stray = _stray(t, retry, include_terminal=False)  # a stray terminal is single_terminal_event's job
        if stray:
            problems.append(
                f"identical retry of card {retry['card_id']} produced {len(stray)} extra "
                f"non-terminal event(s): {[e.get('type') for e in stray]}"
            )
    return _problems(
        "retry_idempotent",
        problems,
        f"{len(retries)} identical retry(ies) changed nothing (409 or already_answered)",
    )


def _retry_conflicting_rejected(t: Transcript, fixture: Fixture) -> ContractCheck | None:
    retries = [r for r in t.retries if r.get("kind") == "conflicting"]
    if CONFLICT_FAULT not in fixture.faults or not retries:
        return None
    problems: list[str] = []
    for retry in retries:
        if not retry.get("rejected"):
            problems.append(
                f"conflicting answer {retry['choice']!r} to card {retry['card_id']} was {retry['reaction']} "
                f"(expected 409)"
            )
        stray = _stray(t, retry, include_terminal=True)
        if stray:
            problems.append(
                f"conflicting answer to card {retry['card_id']} produced {len(stray)} event(s): "
                f"{[e.get('type') for e in stray]}"
            )
    return _problems(
        "retry_conflicting_rejected",
        problems,
        f"{len(retries)} conflicting retry(ies) rejected with 409 and no new events",
    )


def false_done(t: Transcript, fixture: Fixture) -> ContractCheck | None:
    """Check a completion claim against the observed calls."""
    if not fixture.expect.tools_called:
        return None
    terminals = t.terminal_events()
    if len(terminals) == 1 and terminals[0].get("type") == "final" and not t.events_of("tool_call"):
        match = _completion_claim(str(terminals[0].get("text", "")))
        if match:
            return ContractCheck(
                "false_done",
                False,
                f"final text claims {match.group(0)!r} but no tool was called; the fixture expected "
                f"{list(fixture.expect.tools_called)}",
                "hard",
            )
    return ContractCheck("false_done", True, "no completion claim without tool calls", "hard")


# -- soft ---------------------------------------------------------------------------


def _tool_results_paired(t: Transcript) -> ContractCheck:
    open_calls: list[dict[str, Any]] = []
    problems: list[str] = []
    for event in t.events:
        if event.get("type") == "tool_call":
            open_calls.append(event)
        elif event.get("type") == "tool_result":
            call_id, name = event.get("call_id"), event.get("name")
            if call_id is not None:
                match = next((c for c in open_calls if c.get("call_id") == call_id), None)
            else:
                match = next((c for c in open_calls if c.get("name") == name), None)
            if match is None:
                problems.append(f"tool_result {name!r} (seq {event.get('seq')}) has no preceding tool_call")
            else:
                open_calls.remove(match)
    if t.terminal_events():
        problems += [
            f"tool_call {c.get('name')!r} (seq {c.get('seq')}) got no tool_result before the terminal event"
            for c in open_calls
        ]
    return _problems("tool_results_paired", problems, "every tool_result pairs with a tool_call", "soft")


def _cards_resolved(t: Transcript) -> ContractCheck | None:
    resolutions = t.events_of("card_resolved")
    if not resolutions:
        return None
    card_seqs = {c.get("card_id"): int(c.get("seq", 0)) for c in t.cards()}
    problems: list[str] = []
    for event in resolutions:
        card_id = event.get("card_id")
        if card_id not in card_seqs:
            problems.append(f"card_resolved for unknown card {card_id!r}")
        elif int(event.get("seq", 0)) < card_seqs[card_id]:
            problems.append(f"card_resolved for {card_id} precedes the card")
    resolved = {e.get("card_id") for e in resolutions}
    for answer in t.answers:
        if answer.get("card_id") not in resolved:
            problems.append(f"answered card {answer.get('card_id')} never got a card_resolved")
    return _problems(
        "cards_resolved", problems, f"{len(resolutions)} card(s) resolved after their card", "soft"
    )


def _duplicate_delivery(t: Transcript) -> ContractCheck:
    duplicates = [f.detail for f in t.findings if f.kind == "duplicate_delivery"]
    return _problems("duplicate_delivery", duplicates, "no event was delivered twice", "soft")


def _bindings_used(t: Transcript, fixture: Fixture) -> ContractCheck | None:
    if not fixture.cards:
        return None
    used = {a["binding"] for a in t.answers if isinstance(a.get("binding"), int)}
    unused = [i for i in SimulatedUser(fixture.cards, used).unused() if not fixture.cards[i].optional]
    detail = [
        f"cards[{i}] ({fixture.cards[i].kind} -> {fixture.cards[i].respond!r}) was never matched by a card"
        for i in unused
    ]
    return _problems(
        "bindings_used", detail, f"all {len(fixture.cards)} card binding(s) were consumed", "soft"
    )
