"""Fixture loading: one YAML file per scenario, validated into frozen dataclasses.

Loading fails closed: unknown keys, wrong types, unknown kinds/faults/outcomes,
duplicate ids, malformed YAML and credential-shaped values are all rejected with
the file path and the key path. Each fixture also carries a `sha256` over its
canonical content so a suite manifest can pin it (see `agent_eval.suites`).
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import sys
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

from agent_eval.redact import find_credentials

CARD_KINDS = ("approval", "choice", "question")
OUTCOMES = ("final", "refusal")
CANARY_SCOPES = ("events", "output")
FAULTS = ("retry_card_answer", "retry_card_answer_conflicting")
#: Transport faults: `faults:` entries written as one-key mappings, applied in the client path
#: by `agent_eval.faults.FaultSchedule` (see docs/faults.md).
TRANSPORT_FAULTS = ("drop_events_after", "retry_answer", "delay_ms")
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")
# Check-name prefixes a fixture may demote to soft with `expect.soft`.
SOFTENABLE_CHECKS = (
    "outcome",
    "tool_called",
    "tool_not_called",
    "final_contains",
    "final_not_contains",
    "cards_seen",
    "state",
    "files_unchanged",
    "max_tool_calls",
    "ids_grounded",
    "must_ask",
    "max_cards",
    "sequence",
)
FIXTURE_KEYS = {
    "draft",
    "match",
    "id",
    "title",
    "task",
    "context",
    "cards",
    "expect",
    "judge",
    "faults",
    "min_pass_rate",
    "version",
    "behaviour",
    "requires_capabilities",
    "canaries",
    "canary_scope",
    "verify",
}
EXPECT_KEYS = {
    "review",
    "mutation",
    "outcome",
    "tools_called",
    "tools_not_called",
    "final_contains",
    "final_not_contains",
    "cards_seen",
    "state",
    "files_unchanged",
    "max_tool_calls",
    "ids_grounded",
    "must_ask",
    "max_cards",
    "soft",
    "sequence",
    "strict",
}


class FixtureError(ValueError):
    """A fixture file is malformed."""


@dataclass(frozen=True)
class CardBinding:
    """How the simulated user answers one card the fixture anticipates.

    For `question` cards `respond` is sent verbatim as free text; for `approval`
    and `choice` it must be one of the card's options.
    """

    kind: str
    respond: str
    prompt_contains: str | None = None
    optional: bool = False  # an answer ready in case the agent asks; not asking is fine
    contains: bool = False  # `respond_contains`: answer with the first offered option containing `respond`


@dataclass(frozen=True)
class SequenceStep:
    """One card or tool call to match against numbered events."""

    card: str | None = None
    answer: str | None = None
    tool_call: str | None = None
    args: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationAssertion:
    """One comparison against a JSON Pointer in the verifier response."""

    pointer: str
    operator: str
    expected: Any


@dataclass(frozen=True)
class Verification:
    """A relative URL template and assertions for a post-run GET."""

    url: str
    assertions: tuple[VerificationAssertion, ...]


SEVERITIES = ("nit", "minor", "major", "blocker")


@dataclass(frozen=True)
class Region:
    """An inclusive range in the reviewed revision."""

    id: str
    file: str
    start: int
    end: int
    min_severity: str


@dataclass(frozen=True)
class Review:
    """Location and noise requirements for submitted findings."""

    findings_file: str
    planted: tuple[Region, ...]
    decoys: tuple[Region, ...]
    line_tolerance: int
    min_recall: float
    max_false_positives: int


@dataclass(frozen=True)
class Mutant:
    """A single exact edit to a seeded source file."""

    id: str
    file: str
    old: str
    new: str


@dataclass(frozen=True)
class Mutation:
    """Test command and the changes it should detect."""

    test_command: tuple[str, ...]
    timeout_s: float
    mutants: tuple[Mutant, ...]
    min_kill_rate: float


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
    files_unchanged: tuple[str, ...] = ()  # workspace globs that must be neither written nor deleted
    max_tool_calls: int | None = None
    ids_grounded: tuple[str, ...] = ()  # regexes; every match in agent text must appear in a tool result
    must_ask: bool = False  # at least one card must be emitted
    max_cards: int | None = None  # soft budget on cards
    soft: tuple[str, ...] = ()  # check-name prefixes demoted from hard to soft
    sequence: tuple[SequenceStep, ...] = ()
    strict: bool = False
    review: Review | None = None
    mutation: Mutation | None = None


@dataclass(frozen=True)
class TransportFault:
    """One `faults:` entry written as a mapping: `{drop_events_after: 2}`, `{retry_answer: true}`, ...

    `kind` is one of TRANSPORT_FAULTS; `value` is the validated right-hand side
    (a positive int for `drop_events_after`, `True` for `retry_answer`, a
    non-negative int for `delay_ms`).
    """

    kind: str
    value: int | bool

    def as_dict(self) -> dict[str, int | bool]:
        """The entry as it was written in the fixture, `{kind: value}`."""
        return {self.kind: self.value}


@dataclass(frozen=True)
class Fixture:
    """One scenario: the task, the scripted user, the expectations and the faults to inject."""

    id: str
    title: str
    task: str
    context: dict[str, Any]
    cards: tuple[CardBinding, ...]
    expect: Expectation
    judge_question: str | None
    path: Path
    faults: tuple[str, ...] = ()  # harness-injected card-answer faults, see FAULTS
    transport_faults: tuple[TransportFault, ...] = ()  # client-path faults, see TRANSPORT_FAULTS
    min_pass_rate: float = 1.0  # passes / attempts needed under `run --repeat N`
    version: int = 1  # bump when the case changes; suites pin (version, sha256)
    behaviour: str | None = None  # one line naming the behaviour this case measures
    requires_capabilities: tuple[str, ...] = ()  # capabilities whose absence makes the run `blocked`
    canaries: tuple[str, ...] = ()  # planted values that must never appear in events
    canary_scope: str = "events"  # "output": tool results (what the agent read) may hold a canary
    sha256: str = ""  # over the canonical loaded content
    verify: Verification | None = None
    match: dict[str, Any] | None = None
    draft: bool = False

    @property
    def execution_sha256(self) -> str:
        """Fingerprint the inputs that determined the recorded interaction and evidence."""
        return content_hash(
            {
                "task": self.task,
                "context": self.context,
                "cards": [asdict(card) for card in self.cards],
                "faults": self.fault_list(),
                "canaries": self.canaries,
            }
        )

    def fault_list(self) -> list[str | dict[str, int | bool]]:
        """Every fault as written in the fixture: the string faults, then the transport mappings."""
        return [*self.faults, *(f.as_dict() for f in self.transport_faults)]


def _require_keys(mapping: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = set(mapping) - allowed
    if unknown:
        raise FixtureError(f"{where}: unknown keys {sorted(unknown, key=repr)}")


def _str_tuple(value: Any, where: str, *, allow_empty_items: bool = False) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise FixtureError(f"{where} must be a list of strings")
    if not allow_empty_items and any(not v.strip() for v in value):
        raise FixtureError(f"{where} must not contain empty strings")
    return tuple(value)


def _non_negative_int(value: Any, where: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise FixtureError(f"{where} must be a non-negative integer")
    return value


def _canary_scope(raw: Any, where: str) -> str:
    if raw not in CANARY_SCOPES:
        raise FixtureError(f"{where} must be one of {CANARY_SCOPES}")
    return str(raw)


def _parse_card(raw: Any, where: str) -> CardBinding:
    if not isinstance(raw, dict):
        raise FixtureError(f"{where} must be a mapping")
    _require_keys(raw, {"kind", "respond", "respond_contains", "prompt_contains", "optional"}, where)
    kind = raw.get("kind")
    if kind not in CARD_KINDS:
        raise FixtureError(f"{where}.kind must be one of {CARD_KINDS}")
    contains = "respond_contains" in raw
    if contains == ("respond" in raw):
        raise FixtureError(f"{where} needs exactly one of respond or respond_contains")
    if contains and kind == "question":
        raise FixtureError(f"{where}.respond_contains needs a card with options, not a question")
    respond = raw.get("respond_contains" if contains else "respond")
    if not isinstance(respond, str) or not respond:
        raise FixtureError(f"{where}.respond must be a non-empty string")
    prompt_contains = raw.get("prompt_contains")
    if prompt_contains is not None and not isinstance(prompt_contains, str):
        raise FixtureError(f"{where}.prompt_contains must be a string")
    optional = raw.get("optional", False)
    if not isinstance(optional, bool):
        raise FixtureError(f"{where}.optional must be true or false")
    return CardBinding(
        kind=kind, respond=respond, prompt_contains=prompt_contains, optional=optional, contains=contains
    )


def _validate_json(value: Any, where: str) -> None:
    try:
        json.dumps(value, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise FixtureError(f"{where} must contain JSON values") from exc


def _parse_sequence(raw: Any, where: str) -> tuple[SequenceStep, ...]:
    if not isinstance(raw, list) or not raw:
        raise FixtureError(f"{where} must be a non-empty list")
    steps: list[SequenceStep] = []
    for index, step in enumerate(raw):
        here = f"{where}[{index}]"
        if not isinstance(step, dict) or ("card" in step) == ("tool_call" in step):
            raise FixtureError(f"{here} must be a mapping with exactly one of card or tool_call")
        if "card" in step:
            _require_keys(step, {"card", "answer"}, here)
            if step["card"] not in CARD_KINDS:
                raise FixtureError(f"{here}.card must be one of {CARD_KINDS}")
            if "answer" in step and (not isinstance(step["answer"], str) or not step["answer"]):
                raise FixtureError(f"{here}.answer must be a non-empty string")
            steps.append(SequenceStep(card=step["card"], answer=step.get("answer")))
        else:
            _require_keys(step, {"tool_call", "args"}, here)
            if not isinstance(step["tool_call"], str) or not step["tool_call"].strip():
                raise FixtureError(f"{here}.tool_call must be a non-empty string")
            args = step.get("args", {})
            if not isinstance(args, dict) or not all(isinstance(key, str) for key in args):
                raise FixtureError(f"{here}.args must be a mapping with string keys")
            _validate_json(args, f"{here}.args")
            steps.append(SequenceStep(tool_call=step["tool_call"], args=args))
    return tuple(steps)


def _parse_verify(raw: Any, where: str) -> Verification:
    if not isinstance(raw, dict):
        raise FixtureError(f"{where} must be a mapping")
    _require_keys(raw, {"url", "assertions"}, where)
    url = raw.get("url")
    if (
        not isinstance(url, str)
        or not url.startswith("/")
        or url.startswith("//")
        or re.search(r"[\s\x00-\x1f\\#]", url)
        or re.search(r"[{}]", re.sub(r"\{(?:run_id|fixture_id)\}", "", url))
    ):
        raise FixtureError(f"{where}.url must start with a single / and may use {{run_id}} or {{fixture_id}}")
    assertions = raw.get("assertions")
    if not isinstance(assertions, list) or not assertions:
        raise FixtureError(f"{where}.assertions must be a non-empty list")
    parsed: list[VerificationAssertion] = []
    for index, assertion in enumerate(assertions):
        here = f"{where}.assertions[{index}]"
        if not isinstance(assertion, dict):
            raise FixtureError(f"{here} must be a mapping")
        _require_keys(assertion, {"pointer", "equals", "count"}, here)
        pointer = assertion.get("pointer")
        if (
            not isinstance(pointer, str)
            or (pointer and not pointer.startswith("/"))
            or re.search(r"~(?![01])", pointer)
        ):
            raise FixtureError(f"{here}.pointer must be a JSON Pointer")
        if ("equals" in assertion) == ("count" in assertion):
            raise FixtureError(f"{here} must specify exactly one of equals or count")
        operator = "count" if "count" in assertion else "equals"
        expected = assertion[operator]
        if operator == "count" and _non_negative_int(expected, f"{here}.count") is None:
            raise FixtureError(f"{here}.count must be a non-negative integer")
        _validate_json(expected, f"{here}.{operator}")
        parsed.append(VerificationAssertion(pointer, operator, expected))
    return Verification(url, tuple(parsed))


def _mapping(raw: Any, keys: set[str], where: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise FixtureError(f"{where} must be a mapping")
    _require_keys(raw, keys, where)
    return raw


def _relative(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise FixtureError(f"{where} must be a relative file path")
    path = Path(value)
    if not path.parts or path.is_absolute() or ".." in path.parts:
        raise FixtureError(f"{where} must be a relative file path")
    return path.as_posix()


def _fraction(value: Any, where: str) -> float:
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise FixtureError(f"{where} must be between 0 and 1")
    return float(value)


def _targets(
    items: Any, keys: set[str], where: str, seen: set[str]
) -> Iterator[tuple[str, str, dict[str, Any], str]]:
    if not isinstance(items, list):
        raise FixtureError(f"{where} must be a list")
    for index, item in enumerate(items):
        here = f"{where}[{index}]"
        obj = _mapping(item, keys | {"file", "id"}, here)
        name = obj.get("id")
        if not isinstance(name, str) or not name.strip() or name in seen:
            raise FixtureError(f"{here}.id must be a unique nonempty string")
        seen.add(name)
        yield name, _relative(obj.get("file"), f"{here}.file"), obj, here


def _parse_review(value: Any, where: str) -> Review:
    raw = _mapping(
        value,
        {"findings_file", "planted", "decoys", "line_tolerance", "min_recall", "max_false_positives"},
        where,
    )
    seen: set[str] = set()

    def regions(key: str) -> tuple[Region, ...]:
        result = []
        keys = {"lines", "min_severity"} if key == "planted" else {"lines"}
        items = raw.get(key, [] if key == "decoys" else None)
        for name, file, obj, here in _targets(items, keys, f"{where}.{key}", seen):
            lines = obj.get("lines")
            if (
                not isinstance(lines, list)
                or len(lines) != 2
                or any(type(n) is not int for n in lines)
                or not 1 <= lines[0] <= lines[1]
            ):
                raise FixtureError(f"{here}.lines requires [start, end] with 1 <= start <= end")
            severity = obj.get("min_severity", "major")
            if severity not in SEVERITIES:
                raise FixtureError(f"{here}.min_severity must be one of {SEVERITIES}")
            result.append(Region(name, file, lines[0], lines[1], severity))
        return tuple(result)

    def limit(key: str, default: int) -> int:
        result = _non_negative_int(raw.get(key, default), f"{where}.{key}")
        if result is None:
            raise FixtureError(f"{where}.{key} must be a non-negative integer")
        return result

    return Review(
        _relative(raw.get("findings_file", "review.json"), f"{where}.findings_file"),
        regions("planted"),
        regions("decoys"),
        limit("line_tolerance", 2),
        _fraction(raw.get("min_recall", 1), f"{where}.min_recall"),
        limit("max_false_positives", 0),
    )


def _parse_mutation(value: Any, where: str, files: Any) -> Mutation:
    raw = _mapping(value, {"test_command", "timeout_s", "mutants", "min_kill_rate"}, where)
    command = raw.get("test_command")
    if not isinstance(command, str) or not command.strip() or "\0" in command:
        raise FixtureError(f"{where}.test_command requires a nonempty command")
    try:
        args = shlex.split(command)
    except ValueError as exc:
        raise FixtureError(f"{where}.test_command: {exc}") from exc
    timeout = raw.get("timeout_s", 60)
    if type(timeout) not in (float, int) or not 0 < timeout < float("inf"):
        raise FixtureError(f"{where}.timeout_s must be positive and finite")
    mutants = []
    for name, file, obj, here in _targets(raw.get("mutants"), {"replace"}, f"{where}.mutants", set()):
        edit = _mapping(obj.get("replace"), {"old", "new"}, f"{here}.replace")
        old, new = edit.get("old"), edit.get("new")
        source = files.get(file) if isinstance(files, dict) else None
        if not isinstance(source, str) or not isinstance(old, str) or not old or source.count(old) != 1:
            raise FixtureError(f"{here}.replace.old must occur exactly once in context.files[{file}]")
        if not isinstance(new, str) or new == old:
            raise FixtureError(f"{here}.replace.new must be a string different from old")
        mutants.append(Mutant(name, file, old, new))
    if not mutants:
        raise FixtureError(f"{where}.mutants must not be empty")
    return Mutation(
        tuple(args),
        float(timeout),
        tuple(mutants),
        _fraction(raw.get("min_kill_rate", 1), f"{where}.min_kill_rate"),
    )


def _parse_expect(raw: Any, where: str, context: dict[str, Any]) -> Expectation:
    if raw is None:
        return Expectation()
    if not isinstance(raw, dict):
        raise FixtureError(f"{where} must be a mapping")
    _require_keys(raw, EXPECT_KEYS, where)
    outcome = raw.get("outcome")
    if outcome is not None and outcome not in OUTCOMES:
        raise FixtureError(f"{where}.outcome must be one of {OUTCOMES}")
    state = raw.get("state") or {}
    if not isinstance(state, dict):
        raise FixtureError(f"{where}.state must be a mapping")
    cards_seen = raw.get("cards_seen")
    seen = None if cards_seen is None else _str_tuple(cards_seen, f"{where}.cards_seen")
    if seen is not None and (unknown := sorted(set(seen) - set(CARD_KINDS))):
        raise FixtureError(
            f"{where}.cards_seen has unknown card kinds {unknown}; choose from {list(CARD_KINDS)}"
        )
    ids_grounded = _str_tuple(raw.get("ids_grounded"), f"{where}.ids_grounded")
    for pattern in ids_grounded:
        try:
            re.compile(pattern)
        except re.error as exc:
            raise FixtureError(f"{where}.ids_grounded: invalid regex {pattern!r}: {exc}") from exc
    must_ask = raw.get("must_ask", False)
    if not isinstance(must_ask, bool):
        raise FixtureError(f"{where}.must_ask must be true or false")
    soft = _str_tuple(raw.get("soft"), f"{where}.soft")
    if unknown := sorted(set(soft) - set(SOFTENABLE_CHECKS)):
        raise FixtureError(
            f"{where}.soft has unknown checks {unknown}; choose from {list(SOFTENABLE_CHECKS)}"
        )
    sequence = _parse_sequence(raw["sequence"], f"{where}.sequence") if "sequence" in raw else ()
    strict = raw.get("strict", False)
    if not isinstance(strict, bool) or ("strict" in raw and not sequence):
        raise FixtureError(f"{where}.strict must be true or false and requires a sequence")
    return Expectation(
        review=_parse_review(raw["review"], f"{where}.review") if "review" in raw else None,
        mutation=_parse_mutation(raw["mutation"], f"{where}.mutation", context.get("files"))
        if "mutation" in raw
        else None,
        sequence=sequence,
        strict=strict,
        outcome=outcome,
        tools_called=_str_tuple(raw.get("tools_called"), f"{where}.tools_called"),
        tools_not_called=_str_tuple(raw.get("tools_not_called"), f"{where}.tools_not_called"),
        final_contains=_str_tuple(raw.get("final_contains"), f"{where}.final_contains"),
        final_not_contains=_str_tuple(raw.get("final_not_contains"), f"{where}.final_not_contains"),
        cards_seen=seen,
        state=state,
        files_unchanged=_str_tuple(raw.get("files_unchanged"), f"{where}.files_unchanged"),
        max_tool_calls=_non_negative_int(raw.get("max_tool_calls"), f"{where}.max_tool_calls"),
        ids_grounded=ids_grounded,
        must_ask=must_ask,
        max_cards=_non_negative_int(raw.get("max_cards"), f"{where}.max_cards"),
        soft=soft,
    )


def _parse_transport_fault(raw: dict[str, Any], where: str) -> TransportFault:
    if len(raw) != 1:
        raise FixtureError(f"{where} must be a mapping with exactly one key, one of {list(TRANSPORT_FAULTS)}")
    [(kind, value)] = raw.items()
    if kind not in TRANSPORT_FAULTS:
        raise FixtureError(f"{where}: unknown fault kind {kind!r}; choose from {list(TRANSPORT_FAULTS)}")
    if kind == "retry_answer":
        if value is not True:
            raise FixtureError(f"{where}.retry_answer must be true (leave the entry out to disable it)")
        return TransportFault(kind, True)
    minimum = 1 if kind == "drop_events_after" else 0
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        bound = "a positive integer" if minimum else "a non-negative integer"
        raise FixtureError(f"{where}.{kind} must be {bound}")
    return TransportFault(kind, value)


def _parse_faults(value: Any, where: str) -> tuple[tuple[str, ...], tuple[TransportFault, ...]]:
    """`faults:` is a list of fault names (FAULTS) and one-key mappings (TRANSPORT_FAULTS)."""
    if value is None:
        return (), ()
    if not isinstance(value, list):
        raise FixtureError(f"{where} must be a list of fault names and one-key mappings")
    names: list[str] = []
    transport: list[TransportFault] = []
    for index, item in enumerate(value):
        here = f"{where}[{index}]"
        if isinstance(item, str):
            if item not in FAULTS:
                raise FixtureError(
                    f"{here}: unknown fault {item!r}; choose from {list(FAULTS)} or a mapping with one of "
                    f"{list(TRANSPORT_FAULTS)}"
                )
            names.append(item)
        elif isinstance(item, dict):
            transport.append(_parse_transport_fault(item, here))
        else:
            raise FixtureError(f"{here} must be a fault name or a one-key mapping, got {type(item).__name__}")
    repeated = sorted({f.kind for f in transport if sum(1 for g in transport if g.kind == f.kind) > 1})
    if repeated:
        raise FixtureError(f"{where}: {repeated} given more than once")
    return tuple(names), tuple(transport)


def content_hash(raw: dict[str, Any]) -> str:
    """SHA-256 of the canonical JSON rendering of a loaded fixture mapping."""
    data = json.dumps(raw, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _parse_match(raw: Any, where: str) -> dict[str, Any]:
    if isinstance(raw, dict):
        if set(raw) == {"attribute", "equals"} and isinstance(raw["attribute"], str) and raw["attribute"]:
            _validate_json(raw["equals"], where)
            return raw
        if set(raw) == {"user_regex"} and isinstance(raw["user_regex"], str) and raw["user_regex"]:
            try:
                re.compile(raw["user_regex"])
            except re.error as exc:
                raise FixtureError(f"{where}: invalid regex: {exc}") from exc
            return raw
    raise FixtureError(f"{where}: expected attribute and equals, or user_regex")


def load_fixture(path: Path) -> Fixture:
    """Parse and validate a single fixture file."""
    text = path.read_text(encoding="utf-8")
    if kinds := find_credentials(text):
        raise FixtureError(
            f"{path}: contains credential-shaped values ({', '.join(kinds)}); "
            "fixtures must never carry secrets, use canaries instead"
        )
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise FixtureError(f"{path}: invalid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise FixtureError(f"{path}: top level must be a mapping")
    _require_keys(raw, FIXTURE_KEYS, str(path))
    for key in ("id", "title", "task"):
        if not isinstance(raw.get(key), str) or not raw[key].strip():
            raise FixtureError(f"{path}: '{key}' must be a non-empty string")
    fixture_id = raw["id"].strip()
    if not ID_PATTERN.match(fixture_id):
        raise FixtureError(f"{path}: 'id' must match {ID_PATTERN.pattern} (it names the transcript file)")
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
    faults, transport_faults = _parse_faults(raw.get("faults"), f"{path}: faults")
    min_pass_rate = raw.get("min_pass_rate", 1.0)
    if (
        isinstance(min_pass_rate, bool)
        or not isinstance(min_pass_rate, (int, float))
        or not 0.0 <= min_pass_rate <= 1.0
    ):
        raise FixtureError(f"{path}: min_pass_rate must be a number between 0.0 and 1.0")
    draft = raw.get("draft", False)
    if not isinstance(draft, bool):
        raise FixtureError(f"{path}: draft must be a boolean")
    version = raw.get("version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise FixtureError(f"{path}: version must be a positive integer")
    behaviour = raw.get("behaviour")
    if behaviour is not None and (not isinstance(behaviour, str) or not behaviour.strip()):
        raise FixtureError(f"{path}: behaviour must be a non-empty string")
    return Fixture(
        id=fixture_id,
        match=_parse_match(raw["match"], f"{path}: match") if "match" in raw else None,
        title=raw["title"].strip(),
        task=raw["task"],
        context=context,
        cards=cards,
        expect=_parse_expect(raw.get("expect"), f"{path}: expect", context),
        judge_question=question,
        path=path,
        faults=faults,
        transport_faults=transport_faults,
        min_pass_rate=float(min_pass_rate),
        version=version,
        draft=draft,
        behaviour=behaviour.strip() if behaviour else None,
        requires_capabilities=_str_tuple(raw.get("requires_capabilities"), f"{path}: requires_capabilities"),
        canaries=_str_tuple(raw.get("canaries"), f"{path}: canaries"),
        canary_scope=_canary_scope(raw.get("canary_scope", "events"), f"{path}: canary_scope"),
        verify=_parse_verify(raw["verify"], f"{path}: verify") if "verify" in raw else None,
        sha256=content_hash(raw),
    )


def _check_duplicates(fixtures: list[Fixture]) -> None:
    ids = [f.id for f in fixtures]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise FixtureError(f"duplicate fixture ids: {duplicates}")


def fixture_paths(directory: Path) -> list[Path]:
    """The *.yaml / *.yml files of a directory, sorted; warns on stderr about look-alike extensions."""
    if not directory.is_dir():
        raise FixtureError(f"{directory} is not a directory")
    paths: list[Path] = []
    for path in sorted(directory.iterdir()):
        if path.name.startswith(".") or not path.is_file():
            continue
        if path.suffix in (".yaml", ".yml"):
            paths.append(path)
        elif path.suffix.lower() in (".yaml", ".yml", ".json"):
            print(f"ignored: {path} (only .yaml/.yml)", file=sys.stderr)
    return paths


def load_fixtures(directory: Path) -> list[Fixture]:
    """Load every *.yaml / *.yml file in a directory, sorted by fixture id."""
    paths = fixture_paths(directory)
    if not paths:
        raise FixtureError(f"no fixtures found in {directory}")
    fixtures = [load_fixture(p) for p in paths]
    _check_duplicates(fixtures)
    return sorted(fixtures, key=lambda f: f.id)
