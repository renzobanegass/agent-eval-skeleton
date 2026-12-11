"""Match ordered fixture steps against numbered events."""

from __future__ import annotations

import json
from typing import Any

from agent_eval.fixtures import SequenceStep


def json_equal(actual: Any, expected: Any) -> bool:
    """Compare JSON values structurally, keeping booleans distinct from numbers."""
    if isinstance(expected, dict):
        return (
            isinstance(actual, dict)
            and actual.keys() == expected.keys()
            and all(json_equal(actual[key], value) for key, value in expected.items())
        )
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(actual) == len(expected)
            and all(json_equal(a, b) for a, b in zip(actual, expected, strict=True))
        )
    if isinstance(actual, bool) != isinstance(expected, bool):
        return False
    return bool(actual == expected)


def _matches(
    step: SequenceStep, event: dict[str, Any], card_kind: str | None, card_answer: str | None
) -> bool:
    if step.card is not None:
        if step.answer is None:
            return event.get("type") == "card" and event.get("kind") == step.card
        if event.get("type") == "card":
            return event.get("kind") == step.card and card_answer == step.answer
        return (
            event.get("type") == "card_resolved"
            and card_kind == step.card
            and event.get("outcome") == "answered"
            and event.get("choice") == step.answer
        )
    if event.get("type") != "tool_call" or event.get("name") != step.tool_call:
        return False
    args = event.get("args")
    return not step.args or (
        isinstance(args, dict)
        and all(key in args and json_equal(args[key], value) for key, value in step.args.items())
    )


def sequence_match(
    steps: tuple[SequenceStep, ...],
    events: list[dict[str, Any]],
    answers: list[dict[str, Any]],
    *,
    strict: bool,
) -> tuple[bool, str]:
    """Return the match result and the first unmatched step of the longest matching prefix."""
    resolved_ids = {str(e.get("card_id")) for e in events if e.get("type") == "card_resolved"}
    accepted = {
        (str(a.get("card_id")), a.get("seen")): a.get("choice")
        for a in answers
        if str(a.get("card_id")) not in resolved_ids
    }
    kinds: dict[str, str] = {}
    active: list[int] = []
    matched = 0
    failure_index = 1
    for index, event in enumerate(events, start=1):
        card_id = str(event.get("card_id"))
        if event.get("type") == "card":
            kinds[card_id] = str(event.get("kind"))
        kind = kinds.get(card_id)
        answer = accepted.get((card_id, event.get("seq")))
        if strict:
            # A new contiguous match can start at any event, including inside an earlier candidate.
            active = [length + 1 for length in [*active, 0] if _matches(steps[length], event, kind, answer)]
            prefix = max(active, default=0)
        else:
            prefix = matched + int(_matches(steps[matched], event, kind, answer))
        if prefix == len(steps):
            return True, f"matched all {prefix} steps through event index {index}"
        if prefix > matched:
            matched = prefix
            failure_index = index + 1
    step = steps[matched]
    if step.card is not None:
        description = f"card {step.card!r}" + (f" answered {step.answer!r}" if step.answer else "")
    else:
        description = f"tool_call {step.tool_call!r} with args {json.dumps(step.args, sort_keys=True)}"
    if not strict:
        failure_index = len(events) + 1
    location = f"event index {failure_index}"
    if failure_index > len(events):
        location += " (end of events)"
    return False, f"step {matched + 1} ({description}) unmatched at {location}"
