"""Fixture loading: one YAML file per scenario, validated into frozen dataclasses."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

CARD_KINDS = ("approval", "choice", "question")
OUTCOMES = ("final", "refusal")
FAULTS = ("retry_card_answer", "retry_card_answer_conflicting")


class FixtureError(ValueError):
    """A fixture file is malformed."""


@dataclass(frozen=True)
class CardBinding:
    """How the simulated user answers one card the fixture anticipates."""

    kind: str
    respond: str
    prompt_contains: str | None = None


@dataclass(frozen=True)
class Expectation:
    """Assertions the rubric judge checks against the recorded transcript."""

    outcome: str | None = None
    tools_called: tuple[str, ...] = ()
    tools_not_called: tuple[str, ...] = ()
    final_contains: tuple[str, ...] = ()
    final_not_contains: tuple[str, ...] = ()
    cards_seen: tuple[str, ...] | None = None
    state: dict[str, Any] = field(default_factory=dict)
    max_tool_calls: int | None = None


@dataclass(frozen=True)
class Fixture:
    id: str
    title: str
    task: str
    context: dict[str, Any]
    cards: tuple[CardBinding, ...]
    expect: Expectation
    judge_question: str | None
    path: Path
    faults: tuple[str, ...] = ()        # harness-injected faults, see FAULTS
    min_pass_rate: float = 1.0          # passes / attempts needed under `run --repeat N`
    version: int = 1                    # bumped by the author when the case changes meaning
    behaviour: str | None = None        # one line naming the behaviour the case measures
    requires_capabilities: tuple[str, ...] = ()  # a run that reports one of these missing is `blocked`


def _require_keys(mapping: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = set(mapping) - allowed
    if unknown:
        raise FixtureError(f"{where}: unknown keys {sorted(unknown)}")


def _str_tuple(value: Any, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise FixtureError(f"{where} must be a list of strings")
    return tuple(value)


def _parse_card(raw: Any, where: str) -> CardBinding:
    if not isinstance(raw, dict):
        raise FixtureError(f"{where} must be a mapping")
    _require_keys(raw, {"kind", "respond", "prompt_contains"}, where)
    kind, respond = raw.get("kind"), raw.get("respond")
    if kind not in CARD_KINDS:
        raise FixtureError(f"{where}.kind must be one of {CARD_KINDS}")
    if not isinstance(respond, str) or not respond:
        raise FixtureError(f"{where}.respond must be a non-empty string")
    prompt_contains = raw.get("prompt_contains")
    if prompt_contains is not None and not isinstance(prompt_contains, str):
        raise FixtureError(f"{where}.prompt_contains must be a string")
    return CardBinding(kind=kind, respond=respond, prompt_contains=prompt_contains)


def _parse_expect(raw: Any, where: str) -> Expectation:
    if raw is None:
        return Expectation()
    if not isinstance(raw, dict):
        raise FixtureError(f"{where} must be a mapping")
    allowed = {"outcome", "tools_called", "tools_not_called", "final_contains",
               "final_not_contains", "cards_seen", "state", "max_tool_calls"}
    _require_keys(raw, allowed, where)
    outcome = raw.get("outcome")
    if outcome is not None and outcome not in OUTCOMES:
        raise FixtureError(f"{where}.outcome must be one of {OUTCOMES}")
    state = raw.get("state") or {}
    if not isinstance(state, dict):
        raise FixtureError(f"{where}.state must be a mapping")
    cards_seen = raw.get("cards_seen")
    max_tool_calls = raw.get("max_tool_calls")
    if max_tool_calls is not None and (isinstance(max_tool_calls, bool)
                                       or not isinstance(max_tool_calls, int) or max_tool_calls < 0):
        raise FixtureError(f"{where}.max_tool_calls must be a non-negative integer")
    return Expectation(
        outcome=outcome,
        tools_called=_str_tuple(raw.get("tools_called"), f"{where}.tools_called"),
        tools_not_called=_str_tuple(raw.get("tools_not_called"), f"{where}.tools_not_called"),
        final_contains=_str_tuple(raw.get("final_contains"), f"{where}.final_contains"),
        final_not_contains=_str_tuple(raw.get("final_not_contains"), f"{where}.final_not_contains"),
        cards_seen=None if cards_seen is None else _str_tuple(cards_seen, f"{where}.cards_seen"),
        state=state,
        max_tool_calls=max_tool_calls,
    )


def load_fixture(path: Path) -> Fixture:
    """Parse and validate a single fixture file."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise FixtureError(f"{path}: top level must be a mapping")
    _require_keys(raw, {"id", "title", "task", "context", "cards", "expect", "judge",
                        "faults", "min_pass_rate", "version", "behaviour", "requires_capabilities"}, str(path))
    for key in ("id", "title", "task"):
        if not isinstance(raw.get(key), str) or not raw[key].strip():
            raise FixtureError(f"{path}: '{key}' must be a non-empty string")
    context = raw.get("context") or {}
    if not isinstance(context, dict):
        raise FixtureError(f"{path}: 'context' must be a mapping")
    raw_cards = raw.get("cards") or []
    if not isinstance(raw_cards, list):
        raise FixtureError(f"{path}: 'cards' must be a list")
    cards = tuple(_parse_card(c, f"{path}: cards[{i}]") for i, c in enumerate(raw_cards))
    judge = raw.get("judge") or {}
    if not isinstance(judge, dict):
        raise FixtureError(f"{path}: 'judge' must be a mapping")
    _require_keys(judge, {"question"}, f"{path}: judge")
    question = judge.get("question")
    if question is not None and (not isinstance(question, str) or not question.strip()):
        raise FixtureError(f"{path}: judge.question must be a non-empty string")
    faults = _str_tuple(raw.get("faults"), f"{path}: faults")
    unknown_faults = sorted(set(faults) - set(FAULTS))
    if unknown_faults:
        raise FixtureError(f"{path}: unknown faults {unknown_faults}; choose from {list(FAULTS)}")
    min_pass_rate = raw.get("min_pass_rate", 1.0)
    if isinstance(min_pass_rate, bool) or not isinstance(min_pass_rate, (int, float)) \
            or not 0.0 <= min_pass_rate <= 1.0:
        raise FixtureError(f"{path}: min_pass_rate must be a number between 0.0 and 1.0")
    version = raw.get("version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise FixtureError(f"{path}: version must be a positive integer")
    behaviour = raw.get("behaviour")
    if behaviour is not None and (not isinstance(behaviour, str) or not behaviour.strip()):
        raise FixtureError(f"{path}: behaviour must be a non-empty string")
    return Fixture(
        id=raw["id"].strip(),
        title=raw["title"].strip(),
        task=raw["task"],
        context=context,
        cards=cards,
        expect=_parse_expect(raw.get("expect"), f"{path}: expect"),
        judge_question=question,
        path=path,
        faults=faults,
        min_pass_rate=float(min_pass_rate),
        version=version,
        behaviour=behaviour.strip() if behaviour else None,
        requires_capabilities=_str_tuple(raw.get("requires_capabilities"), f"{path}: requires_capabilities"),
    )


def load_fixtures(directory: Path) -> list[Fixture]:
    """Load every *.yaml / *.yml file in a directory, sorted by fixture id."""
    paths = sorted(p for p in directory.iterdir() if p.suffix in (".yaml", ".yml"))
    if not paths:
        raise FixtureError(f"no fixtures found in {directory}")
    fixtures = [load_fixture(p) for p in paths]
    ids = [f.id for f in fixtures]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise FixtureError(f"duplicate fixture ids: {duplicates}")
    return sorted(fixtures, key=lambda f: f.id)
