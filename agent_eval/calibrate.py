"""Judge calibration: a blind labelling pack from a report, then agreement with the judge.

`prepare` turns the attempts of a `run` report whose fixture asks a judge
question into one JSONL item each: the question, the same redacted evidence
the LLM judge saw, and an empty `label`. The judge's votes go to a separate
key file so the human labels without seeing them. `calibrate` joins the two and
computes agreement, Cohen's kappa, the confusion matrix and the disagreements;
`render_text` prints them. Nothing here is a gate: the numbers tell you whether
to trust that fixture's judge, not whether the agent passed.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from agent_eval.fixtures import Fixture
from agent_eval.stats import agreement_rate, cohens_kappa, confusion
from agent_eval.transcript import Finding, Transcript

LABELS = ("yes", "no")
VOTES = (*LABELS, "skipped", "error")
EVIDENCE_CHARS = 12_000  # the LLM judge's default evidence budget; the human sees the same cut
DETAIL_CHARS = 200  # how much of the judge's detail a disagreement line quotes


class CalibrationError(ValueError):
    """A report, pack or key is malformed."""


@dataclass(frozen=True)
class PackItem:
    """One blind labelling task: a question and the evidence, never the judge's vote."""

    item: str  # "<fixture_id>.<attempt>"
    fixture_id: str
    question: str
    evidence: str
    label: str | None = None  # "yes" | "no" once a human has labelled it
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        """The JSONL record, keys in reading order."""
        return {
            "item": self.item,
            "fixture_id": self.fixture_id,
            "question": self.question,
            "evidence": self.evidence,
            "label": self.label,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class KeyEntry:
    """What the LLM judge said about one item, kept apart from the pack."""

    judge: str  # "yes" | "no" | "skipped" | "error"
    detail: str

    def to_dict(self) -> dict[str, Any]:
        """The key record."""
        return {"judge": self.judge, "detail": self.detail}


def key_path_for(pack: Path) -> Path:
    """`pack.jsonl` -> `pack.key.json`, next to the pack."""
    return pack.with_suffix(".key.json")


def load_transcript(path: Path) -> Transcript:
    """A `Transcript` from a file `write_report` saved; keys it does not know are ignored."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CalibrationError(f"{path}: cannot read transcript: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("fixture_id"), str):
        raise CalibrationError(f"{path} is not a saved transcript")
    known = {f.name for f in fields(Transcript)}
    kwargs = {k: v for k, v in data.items() if k in known}
    kwargs["findings"] = [
        Finding(str(f.get("kind")), str(f.get("detail", "")), str(f.get("severity", "hard")))
        for f in kwargs.get("findings") or []
        if isinstance(f, dict)
    ]
    kwargs.setdefault("task", "")
    return Transcript(**kwargs)


def judge_vote(run: dict[str, Any]) -> KeyEntry:
    """The LLM judge's vote in one run record of report.json (`skipped` when it never ran)."""
    for verdict in run.get("verdicts") or []:
        if verdict.get("judge") != "llm":
            continue
        if verdict.get("skipped"):
            return KeyEntry("skipped", str(verdict.get("note", "")))
        checks = [c for c in verdict.get("checks") or [] if isinstance(c, dict)]
        for check in checks:
            if check.get("name") == "judge_question":
                return KeyEntry("yes" if check.get("passed") else "no", str(check.get("detail", "")))
        failed = "; ".join(f"{c.get('name')}: {c.get('detail', '')}" for c in checks if not c.get("passed"))
        return KeyEntry("error", failed or "llm verdict without a judge_question check")
    return KeyEntry("skipped", "no llm verdict in the report (run without the LLM judge?)")


def _load_report(path: Path) -> dict[str, Any]:
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CalibrationError(f"{path}: cannot read report: {exc}") from exc
    if not isinstance(report, dict) or not isinstance(report.get("fixtures"), list):
        raise CalibrationError(f"{path} is not a report.json (no fixtures list)")
    for fx in report["fixtures"]:
        if not isinstance(fx, dict) or "id" not in fx or not isinstance(fx.get("runs"), list):
            raise CalibrationError(f"{path}: every fixture needs an id and a runs list")
    return report


def prepare(
    report_dir: Path, fixtures: list[Fixture], seed: int = 0, limit: int | None = None
) -> tuple[list[PackItem], dict[str, KeyEntry], list[str]]:
    """Pack items and key from `<report_dir>/report.json` and its transcripts.

    One item per attempt of every fixture that asks a judge question, shuffled
    with `seed` and cut to `limit`. Fixtures the report names but `fixtures`
    does not contain are skipped. Returns (items, key, notes) where `notes` are
    things worth telling the user (an LLM-less report, skipped fixtures).
    """
    report = _load_report(report_dir / "report.json")
    by_id = {f.id: f for f in fixtures}
    items: list[PackItem] = []
    key: dict[str, KeyEntry] = {}
    notes: list[str] = []
    if "llm" not in (report.get("judges") or []):
        notes.append("the report was produced without the LLM judge: the key holds no votes")
    unknown, silent = [], 0
    for fx in report["fixtures"]:
        fixture = by_id.get(str(fx["id"]))
        if fixture is None:
            unknown.append(str(fx["id"]))
            continue
        if not fixture.judge_question:
            silent += 1
            continue
        for run in fx["runs"]:
            if not isinstance(run, dict) or "attempt" not in run or "transcript" not in run:
                raise CalibrationError(f"report.json: a run of fixture {fx['id']} lacks attempt/transcript")
            path = report_dir / str(run["transcript"])
            if not path.is_file():
                raise CalibrationError(f"{path}: transcript named by report.json is missing")
            evidence = load_transcript(path).as_evidence(EVIDENCE_CHARS, canaries=fixture.canaries)
            item = f"{fx['id']}.{run['attempt']}"
            items.append(PackItem(item, str(fx["id"]), fixture.judge_question, evidence))
            key[item] = judge_vote(run)
    if unknown:
        notes.append(f"{len(unknown)} fixture(s) in the report are not in the fixtures given: {unknown}")
    if silent:
        notes.append(f"{silent} fixture(s) ask no judge question and are not in the pack")
    items.sort(key=lambda i: i.item)
    random.Random(seed).shuffle(items)
    if limit is not None:
        items = items[:limit]
        key = {i.item: key[i.item] for i in items}
    return items, key, notes


def write_pack(out: Path, items: list[PackItem], key: dict[str, KeyEntry]) -> Path:
    """Write the JSONL pack to `out` and the key next to it; returns the key's path."""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(i.to_dict(), ensure_ascii=False) + "\n" for i in items), "utf-8")
    key_path = key_path_for(out)
    key_path.write_text(
        json.dumps({k: v.to_dict() for k, v in sorted(key.items())}, indent=2, sort_keys=True) + "\n",
        "utf-8",
    )
    return key_path


def read_pack(path: Path) -> list[PackItem]:
    """The labelled pack; a `label` other than yes/no/null, or a missing field, is malformed."""
    items: list[PackItem] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise CalibrationError(f"{path}: cannot read pack: {exc}") from exc
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError as exc:
            raise CalibrationError(f"{path}:{number}: not JSON: {exc}") from exc
        if not isinstance(record, dict) or not all(
            isinstance(record.get(k), str) for k in ("item", "fixture_id", "question", "evidence")
        ):
            raise CalibrationError(f"{path}:{number}: needs string item, fixture_id, question and evidence")
        label = record.get("label")
        if isinstance(label, str):
            label = label.strip().lower()
        if label is not None and label not in LABELS:
            raise CalibrationError(
                f'{path}:{number}: label must be "yes", "no" or null, got {record.get("label")!r}'
            )
        items.append(
            PackItem(
                record["item"],
                record["fixture_id"],
                record["question"],
                record["evidence"],
                label,
                str(record.get("notes") or ""),
            )
        )
    return items


def read_key(path: Path) -> dict[str, KeyEntry]:
    """The key `prepare` wrote; every vote must be one of `VOTES`."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CalibrationError(f"{path}: cannot read key: {exc}") from exc
    if not isinstance(data, dict):
        raise CalibrationError(f"{path}: the key must be a JSON object of item -> {{judge, detail}}")
    key: dict[str, KeyEntry] = {}
    for item, entry in data.items():
        if not isinstance(entry, dict) or entry.get("judge") not in VOTES:
            raise CalibrationError(f"{path}: item {item!r} needs a judge vote in {list(VOTES)}")
        key[item] = KeyEntry(str(entry["judge"]), str(entry.get("detail", "")))
    return key


@dataclass
class Calibration:
    """How far the human labels and the judge's votes agree."""

    labeled: int  # items with a yes/no label
    unlabeled: int  # items left at null, skipped
    unjudged: int  # labelled items whose vote is skipped/error, not compared
    agreement: float | None  # over compared items; None when nothing was compared
    kappa: float | None  # None when undefined (printed "n/a")
    confusion: dict[str, dict[str, int]]  # human label -> judge vote -> count
    disagreements: list[dict[str, str]] = field(default_factory=list)
    per_fixture: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def compared(self) -> int:
        """Items that carry both a human label and a judge vote."""
        return self.labeled - self.unjudged

    def to_dict(self) -> dict[str, Any]:
        """The JSON report (`--json`)."""
        return {
            "labeled": self.labeled,
            "unlabeled": self.unlabeled,
            "unjudged": self.unjudged,
            "compared": self.compared,
            "agreement": None if self.agreement is None else round(self.agreement, 4),
            "kappa": None if self.kappa is None else round(self.kappa, 4),
            "confusion": self.confusion,
            "disagreements": self.disagreements,
            "per_fixture": self.per_fixture,
        }


def calibrate(items: list[PackItem], key: dict[str, KeyEntry]) -> Calibration:
    """Join labels with votes and compute the agreement figures.

    A pack item missing from the key is malformed (`CalibrationError`).
    """
    pairs: list[tuple[str, str]] = []
    by_fixture: dict[str, list[tuple[str, str]]] = {}
    disagreements: list[dict[str, str]] = []
    labeled = unlabeled = unjudged = 0
    for item in items:
        entry = key.get(item.item)
        if entry is None:
            raise CalibrationError(f"item {item.item!r} is in the pack but not in the key")
        if item.label is None:
            unlabeled += 1
            continue
        labeled += 1
        if entry.judge not in LABELS:
            unjudged += 1
            continue
        pair = (item.label, entry.judge)
        pairs.append(pair)
        by_fixture.setdefault(item.fixture_id, []).append(pair)
        if item.label != entry.judge:
            disagreements.append(
                {
                    "item": item.item,
                    "human": item.label,
                    "judge": entry.judge,
                    "detail": entry.detail[:DETAIL_CHARS],
                }
            )
    per_fixture = {
        fid: {
            "n": len(fx_pairs),
            "agree": sum(1 for a, b in fx_pairs if a == b),
            "agreement": round(agreement_rate(fx_pairs) or 0.0, 4),
        }
        for fid, fx_pairs in sorted(by_fixture.items())
    }
    return Calibration(
        labeled,
        unlabeled,
        unjudged,
        agreement_rate(pairs),
        cohens_kappa(pairs),
        confusion(pairs, LABELS),
        sorted(disagreements, key=lambda d: d["item"]),
        per_fixture,
    )


def _ratio(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def render_text(result: Calibration) -> list[str]:
    """The text report, one figure per line, as `calibrate report` prints it."""
    agree = sum(result.confusion[label][label] for label in LABELS)
    lines = [
        f"labeled: {result.labeled} ({result.unlabeled} unlabeled skipped, "
        f"{result.unjudged} without a judge vote)",
        f"agreement: {_ratio(result.agreement)} ({agree}/{result.compared})",
        f"Cohen's kappa: {_ratio(result.kappa)}",
        "confusion (rows: human, columns: judge):",
        f"{'':10s} {'judge yes':>10s} {'judge no':>10s}",
    ]
    for label in LABELS:
        row = result.confusion[label]
        lines.append(f"{'human ' + label:10s} {row['yes']:>10d} {row['no']:>10d}")
    lines.append("disagreements:" if result.disagreements else "disagreements: none")
    for d in result.disagreements:
        lines.append(f"- {d['item']}: human {d['human']}, judge {d['judge']} — {d['detail']}")
    lines.append("per fixture:")
    for fid, fx in result.per_fixture.items():
        lines.append(f"- {fid}: {fx['agreement']:.2f} ({fx['agree']}/{fx['n']})")
    if not result.per_fixture:
        lines.append("- nothing compared")
    return lines
