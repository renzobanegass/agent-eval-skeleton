"""Deterministic JSON + Markdown reports, ordered by fixture id, free of timestamps.

Statuses, from least to most severe: pass < blocked < partial < fail < error.
`decide_status` is the one place that rule lives; `write_report` is the report
write boundary for redacting transcripts.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Any

from agent_eval import __version__, usage
from agent_eval.fixtures import Fixture
from agent_eval.judge import HARD, SOFT, Verdict
from agent_eval.redact import redact, redact_tool_outputs
from agent_eval.stats import FEW_TRIALS, format_interval, pass_at_k, summarize, wilson
from agent_eval.transcript import Finding, Transcript

STATUS_ORDER = ("pass", "blocked", "partial", "fail", "error")  # ascending severity
FAILING_STATUSES = ("fail", "error")  # what makes `run` exit 1 (plus partial under --strict)
#: Findings that mean the run could not be judged at all: the attempt is `error`, no judge runs.
ERROR_FINDINGS = ("provider_error", "agent_error", "contract_violation", "agent_exception")
#: Findings the harness tolerates and reports: on their own they make the attempt `partial`, never `fail`.
SOFT_FINDINGS = ("duplicate_delivery",)


def finding_severity(kind: str) -> str:
    """The severity of a finding by its kind.

    "error" for `ERROR_FINDINGS`, "soft" for `SOFT_FINDINGS`, "hard" for the
    rest (`unexpected_card`, `answer_rejected`, `timeout`, `replay_inconsistent`,
    `answer_not_idempotent`).
    """
    if kind in ERROR_FINDINGS:
        return "error"
    if kind in SOFT_FINDINGS:
        return SOFT
    return HARD


def transcript_name(fixture_id: str, repeat: int, attempt: int) -> str:
    """The filename of a single or repeated attempt's transcript."""
    return f"{fixture_id}.json" if repeat == 1 else f"{fixture_id}.{attempt}.json"


@dataclass
class AttemptResult:
    """One run of one fixture, judged."""

    attempt: int
    status: str
    verdicts: list[Verdict] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    error: str | None = None
    transcript: Transcript | None = None
    faults: list[str | dict[str, int | bool]] = field(default_factory=list)  # the fixture's faults as written

    def transcript_name(self, fixture_id: str, repeat: int) -> str:
        """`<id>.json` for single runs, `<id>.<attempt>.json` under `--repeat`."""
        return transcript_name(fixture_id, repeat, self.attempt)

    @property
    def tool_calls(self) -> int | None:
        """Number of `tool_call` events, or None when nothing was recorded."""
        return len(self.transcript.tool_names()) if self.transcript is not None else None

    def to_dict(self, fixture_id: str, repeat: int, prices: usage.Prices | None = None) -> dict[str, Any]:
        """The JSON record of this attempt (the transcript itself is a separate file)."""
        data = self.transcript.usage if self.transcript else {}
        return {
            **(self.transcript.command if self.transcript and self.transcript.command else {}),
            "metrics": usage.metrics(usage.priced(data, prices) if prices else data),
            "attempt": self.attempt,
            "status": self.status,
            "error": self.error,
            "findings": [asdict(f) for f in self.findings],
            "verdicts": [asdict(v) for v in self.verdicts],
            "faults": list(self.faults),
            "tool_calls": self.tool_calls,
            "transcript": f"transcripts/{self.transcript_name(fixture_id, repeat)}",
        }


@dataclass
class FixtureResult:
    """Every attempt of one fixture (one attempt unless `run --repeat N`)."""

    fixture_id: str
    title: str
    min_pass_rate: float = 1.0
    attempts: list[AttemptResult] = field(default_factory=list)

    @property
    def passes(self) -> int:
        """How many attempts ended `pass`."""
        return sum(1 for a in self.attempts if a.status == "pass")

    @property
    def status(self) -> str:
        """`pass` if enough attempts passed, else the most severe status seen."""
        if self.passes >= self.min_pass_rate * len(self.attempts):
            return "pass"
        return max((a.status for a in self.attempts), key=STATUS_ORDER.index)

    def to_dict(self, fixture: Fixture | None = None, prices: usage.Prices | None = None) -> dict[str, Any]:
        """The JSON record of this fixture: status, pass rate, Wilson interval, tool-call stats, runs."""
        repeat = len(self.attempts)
        counts = [c for c in (a.tool_calls for a in self.attempts) if c is not None]
        runs = [a.to_dict(self.fixture_id, repeat, prices) for a in self.attempts]
        low, high = wilson(self.passes, repeat)
        reviews = [run["review"] for run in runs if "review" in run]
        review_metrics = {}
        if reviews:
            found = sum(len(r["found"]) for r in reviews)
            planted = found + sum(len(r["missed"]) for r in reviews)
            reported = found + sum(len(r["false_positives"]) for r in reviews)
            review_metrics["review"] = dict(
                recall=found / planted if planted else None, precision=found / reported if reported else None
            )
        return {
            **review_metrics,
            "id": self.fixture_id,
            "title": self.title,
            "behaviour": fixture.behaviour if fixture else None,
            "version": fixture.version if fixture else None,
            "sha256": fixture.sha256 if fixture else None,
            "execution_sha256": fixture.execution_sha256 if fixture else None,
            "status": self.status,
            "passes": self.passes,
            "attempts": repeat,
            "min_pass_rate": self.min_pass_rate,
            "pass_rate": round(self.passes / repeat, 4) if repeat else None,
            "wilson_95": [round(low, 4), round(high, 4)],
            "tool_calls": summarize(counts) if counts else None,
            "runs": runs,
            "metrics": usage.aggregate(runs),
        }


def decide_status(verdicts: list[Verdict], findings: list[Finding], error: str | None) -> str:
    """The mechanical rule: error > failed hard check > blocked > failed soft check > pass.

    Findings count with the severity of their kind (`finding_severity`): the
    `ERROR_FINDINGS` make the attempt `error` like an explicit `error` string,
    `duplicate_delivery` is soft, everything else (`unexpected_card`,
    `answer_rejected`, `timeout`, `replay_inconsistent`, `answer_not_idempotent`)
    is hard. A verdict that failed without naming
    a check counts as a failed hard check. `blocked` applies only when a
    required capability was declared missing and nothing hard failed, so a run
    that is both broken and blocked reads as broken.
    """
    severities = {finding_severity(f.kind) for f in findings}
    if error or "error" in severities:
        return "error"
    live = [v for v in verdicts if not v.skipped]
    hard = (
        HARD in severities
        or any(v.failed(HARD) for v in live)
        or any(not v.passed and not v.failed() for v in live)
    )
    if hard:
        return "fail"
    if any(v.blocked_by for v in live):
        return "blocked"
    if SOFT in severities or any(v.failed(SOFT) for v in live):
        return "partial"
    return "pass"


def is_failing(status: str, strict: bool = False) -> bool:
    """Whether a fixture status makes `run` exit 1 (`partial` only under `--strict`)."""
    return status in FAILING_STATUSES or (strict and status == "partial")


def first_identity(results: list[FixtureResult]) -> dict[str, Any]:
    """The first non-empty `identity` any transcript reported, for the report header."""
    for result in results:
        for attempt in result.attempts:
            if attempt.transcript is not None and attempt.transcript.identity:
                return dict(attempt.transcript.identity)
    return {}


def report_date() -> str:
    """UTC day of the run; SOURCE_DATE_EPOCH pins it for reproducible builds and byte-stable tests."""
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    moment = datetime.fromtimestamp(int(epoch), UTC) if epoch else datetime.now(UTC)
    return moment.date().isoformat()


def build_report(
    results: list[FixtureResult],
    agent: str,
    judges: list[str],
    repeat: int = 1,
    *,
    fixtures: list[Fixture] | None = None,
    suite: dict[str, Any] | None = None,
    trial_config: dict[str, Any] | None = None,
    pass_k: tuple[int, ...] = (),
    prices: usage.Prices | None = None,
) -> dict[str, Any]:
    """The report as a JSON-ready dict: tool, agent, identity, suite, judges, summary, fixtures by id."""
    ordered = sorted(results, key=lambda r: r.fixture_id)
    by_id = {f.id: f for f in fixtures or []}
    summary = {status: sum(1 for r in ordered if r.status == status) for status in STATUS_ORDER}
    summary["total"] = len(ordered)
    report: dict[str, Any] = {
        "tool": f"agent-eval-skeleton {__version__}",
        "agent": agent,
        "date": report_date(),
        "identity": first_identity(ordered),
        "suite": suite,
        "judges": judges,
        "repeat": repeat,
        "summary": summary,
        "fixtures": [r.to_dict(by_id.get(r.fixture_id), prices) for r in ordered],
    }

    report["metrics"] = usage.aggregate([r for fx in report["fixtures"] for r in fx["runs"]])
    if prices:
        report["prices_usd_per_million"] = prices
    if trial_config is not None:
        report["trial_config"] = trial_config
    if pass_k:
        records = report["fixtures"]
        for fx in records:
            fx["pass_k"] = {str(k): float(pass_at_k(fx["passes"], fx["attempts"], k)) for k in pass_k}
            fx["attempt_status_counts"] = {
                status: sum(run["status"] == status for run in fx["runs"]) for status in STATUS_ORDER
            }
        mixed = sum(0 < fx["passes"] < fx["attempts"] for fx in records)
        report["reliability"] = {
            "mean_pass_k": {
                str(k): sum(fx["pass_k"][str(k)] for fx in records) / len(records) if records else None
                for k in pass_k
            },
            "fixture_count": len(records),
            "mixed_fixtures": mixed,
            "mixed_fixture_rate": mixed / len(records) if records else None,
        }
    return report


def format_identity(identity: dict[str, Any]) -> str:
    """`name version (build) key=value...` for the report header, or "unknown"."""
    parts = [str(identity[k]) for k in ("name", "version") if identity.get(k)]
    if identity.get("build"):
        parts.append(f"({identity['build']})")
    extra = [f"{k}={identity[k]}" for k in sorted(identity) if k not in ("name", "version", "build")]
    return " ".join(parts + extra) or "unknown"


def format_review(metrics: dict[str, float | None]) -> str:
    """Display pooled review scores, leaving undefined ratios explicit."""

    def percent(value: float | None) -> str:
        return "n/a" if value is None else f"{value:.1%}"

    return f"Review recall {percent(metrics['recall'])} · precision {percent(metrics['precision'])}"


def summary_line(summary: dict[str, int]) -> str:
    """One line with the fixture counts per status."""
    return (
        f"{summary['total']} fixtures: {summary['pass']} pass, {summary['partial']} partial, "
        f"{summary['fail']} fail, {summary['blocked']} blocked, {summary['error']} error"
    )


def _run_lines(run: dict[str, Any]) -> list[str]:
    lines = ["- " + escape(usage.detail(run)).replace("\n", " ")]
    if "exit_code" in run:
        lines.append(f"- Command exit code: {run['exit_code']}")
    if run.get("trace_id"):
        lines.append(f"- Trace `{run['trace_id']}` · Policy `{run['policy_id']}`")
    if run.get("not_applicable"):
        lines.append("- not_applicable: " + ", ".join(run["not_applicable"]))
    for warning in run.get("import_warnings", []):
        lines.append(f"- import warning: {warning}")
    if run["error"]:
        lines.append(f"- error: {run['error']}")
    for finding in run["findings"]:
        soft = " (soft)" if finding.get("severity") == SOFT else ""
        lines.append(f"- finding `{finding['kind']}`{soft}: {finding['detail']}")
    for verdict in run["verdicts"]:
        if verdict["skipped"]:
            lines.append(f"- judge `{verdict['judge']}` skipped: {verdict['note']}")
            continue
        if verdict.get("blocked_by"):
            lines.append(f"- blocked by missing capabilities: {', '.join(verdict['blocked_by'])}")
        if verdict.get("note"):
            lines.append(f"- judge `{verdict['judge']}` note: {verdict['note']}")
        for check in verdict["checks"]:
            box = "x" if check["passed"] else " "
            soft = " (soft)" if check.get("severity") == SOFT and not check["passed"] else ""
            lines.append(f"- [{box}] `{verdict['judge']}` {check['name']}{soft} — {check['detail']}")
    return lines


def fixture_notes(fx: dict[str, Any]) -> list[str]:
    """The short notes of one fixture record: findings, else failed checks, else blockers, plus errors."""
    notes: list[str] = []
    for run in fx["runs"]:
        failed = [
            c["name"] + (" (soft)" if c.get("severity") == SOFT else "")
            for v in run["verdicts"]
            for c in v["checks"]
            if not c["passed"]
        ]
        blocked = [
            f"blocked by: {', '.join(v['blocked_by'])}" for v in run["verdicts"] if v.get("blocked_by")
        ]
        # A finding explains the failed checks downstream of it; show one or the other.
        for note in [f"{f['kind']}: {f['detail']}" for f in run["findings"]] or failed or blocked:
            if note not in notes:
                notes.append(note)
        if run["error"] and run["error"] not in notes:
            notes.append(run["error"])
    return notes


def format_faults(faults: list[Any]) -> str:
    """`retry_card_answer, drop_events_after=2` for the markdown note; "" when there are none."""
    parts = []
    for fault in faults:
        if isinstance(fault, dict):
            parts += [f"{k}={str(v).lower() if isinstance(v, bool) else v}" for k, v in fault.items()]
        else:
            parts.append(str(fault))
    return ", ".join(parts)


def format_tool_calls(fx: dict[str, Any]) -> str:
    """Show a single count or min/median/max across attempts."""
    stats = fx.get("tool_calls")
    if not stats:
        return "—"
    if fx["attempts"] == 1:
        return str(stats["min"])
    return f"{stats['min']}/{stats['median']:g}/{stats['max']}"


def format_pass_k(values: dict[str, Any]) -> str:
    """Format pass^k values in numeric order."""
    return ", ".join(
        f"pass^{k} = {values[k]:.4f}" if values[k] is not None else f"pass^{k} = n/a"
        for k in sorted(values, key=int)
    )


def render_markdown(report: dict[str, Any]) -> str:
    """report.md: header, summary table (one row per fixture) and per-fixture details."""
    s, repeat = report["summary"], report["repeat"]
    header = f"Agent: `{report['agent']}` · Judges: {', '.join(report['judges'])}"
    if report.get("identity"):
        header += f" · Identity: {format_identity(report['identity'])}"
    if report.get("date"):
        header += f" · Date: {report['date']}"
    if report.get("suite"):
        header += f" · Suite: {report['suite']['name']} v{report['suite']['version']}"
    if repeat > 1:
        header += f" · Attempts per fixture: {repeat}"
    lines = ["# Agent eval report", "", header, "", f"**{summary_line(s)}**", ""]
    if source := report.get("regraded_from"):
        lines += [f"Regraded from report SHA-256 `{source}`.", ""]
    if config := report.get("trial_config"):
        lines += [
            "## Trial configuration",
            "",
            "```json",
            json.dumps(config, indent=2, sort_keys=True),
            "```",
            "",
        ]
    if reliability := report.get("reliability"):
        mixed_rate = reliability["mixed_fixture_rate"]
        fraction = f" ({mixed_rate:.1%})" if mixed_rate is not None else ""
        lines += [
            f"**Mean across fixtures** · {format_pass_k(reliability['mean_pass_k'])}",
            f"Mixed results in {reliability['mixed_fixtures']}/{reliability['fixture_count']} fixtures"
            f"{fraction}.",
            "",
        ]
    if 1 < repeat < FEW_TRIALS:
        lines += [
            f"Intervals are Wilson 95% over {repeat} attempts: too few trials for an interval to mean much.",
            "",
        ]
    elif repeat > 1:
        lines += [f"Intervals are Wilson 95% over {repeat} attempts.", ""]
    lines += ["| Fixture | Status | Checks | Tool calls | Notes |", "|---|---|---|---|---|"]
    for fx in report["fixtures"]:
        checks = [c for run in fx["runs"] for v in run["verdicts"] for c in v["checks"]]
        passed = sum(1 for c in checks if c["passed"])
        status = fx["status"]
        if repeat > 1:
            status += f" ({fx['passes']}/{fx['attempts']}, {format_interval(tuple(fx['wilson_95']))})"
        lines.append(
            f"| {fx['id']} | {status} | {passed}/{len(checks)} | {format_tool_calls(fx)} | "
            f"{'; '.join(fixture_notes(fx))} |"
        )
    lines += [
        "",
        "## Cost and latency",
        "",
        "| Fixture | " + " | ".join(usage.HEADERS) + " |",
        "|---|" + "---|" * len(usage.HEADERS),
    ]
    for row in [*report["fixtures"], report]:
        lines.append(f"| {row.get('id', 'All')} | " + " | ".join(usage.cells(row)) + " |")
    lines += ["", "## Details", ""]
    for fx in report["fixtures"]:
        lines += [f"### {fx['id']} — {fx['status']}", "", f"{fx['title']}", ""]
        if "review" in fx:
            lines += [format_review(fx["review"]), ""]
        if fx.get("behaviour"):
            lines += [f"Behaviour: {fx['behaviour']}", ""]
        faults = format_faults(fx["runs"][0].get("faults", [])) if fx["runs"] else ""
        if faults:
            lines += [f"Faults: {faults}", ""]
        if "pass_k" in fx:
            counts = ", ".join(f"{fx['attempt_status_counts'][status]} {status}" for status in STATUS_ORDER)
            lines += [format_pass_k(fx["pass_k"]), "", f"Attempt statuses · {counts}", ""]
        if repeat == 1:
            lines += _run_lines(fx["runs"][0])
        else:
            lines.append(
                f"{fx['passes']}/{fx['attempts']} attempts passed "
                f"(min_pass_rate {fx['min_pass_rate']}, pass rate {fx['pass_rate']:.2f}, "
                f"95% interval {format_interval(tuple(fx['wilson_95']))})"
            )
            for run in fx["runs"]:
                lines += ["", f"#### attempt {run['attempt']} — {run['status']}", ""] + _run_lines(run)
        lines.append("")
    return "\n".join(lines)


def write_report(
    out_dir: Path,
    report: dict[str, Any],
    results: list[FixtureResult],
    fixtures: list[Fixture] | None = None,
    *,
    redact_tool_output: bool = False,
) -> None:
    """Write report.json, report.md and one transcript per attempt; remove stale transcripts.

    Everything written is redacted: credential shapes by pattern, the fixtures'
    canaries by value. With `redact_tool_output` every tool_result output is
    replaced by its size and SHA-256.
    """
    canaries_by_id = {f.id: f.canaries for f in fixtures or []}
    all_canaries = tuple(sorted({c for cs in canaries_by_id.values() for c in cs}))
    transcripts_dir = out_dir / "transcripts"
    transcripts_dir.mkdir(parents=True, exist_ok=True)
    clean = redact(report, all_canaries)
    (out_dir / "report.json").write_text(json.dumps(clean, indent=2, sort_keys=True) + "\n", "utf-8")
    (out_dir / "report.md").write_text(render_markdown(clean), "utf-8")
    written: set[str] = set()
    for result in results:
        for attempt in result.attempts:
            if attempt.transcript is None:
                continue
            name = attempt.transcript_name(result.fixture_id, len(result.attempts))
            payload = attempt.transcript.to_dict()
            if redact_tool_output:
                payload["events"] = redact_tool_outputs(payload["events"])
                if payload.get("replay") is not None:
                    payload["replay"] = redact_tool_outputs(payload["replay"])
            payload = redact(payload, canaries_by_id.get(result.fixture_id, ()))
            (transcripts_dir / name).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", "utf-8")
            written.add(name)
    for stale in transcripts_dir.glob("*.json"):
        if stale.name not in written:
            stale.unlink()
