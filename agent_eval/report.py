"""Deterministic JSON + Markdown reports, ordered by fixture id, free of timestamps."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from agent_eval import __version__
from agent_eval.judge import Verdict
from agent_eval.transcript import Finding, Transcript

STATUS_ORDER = ("pass", "fail", "finding", "error")  # also the order of severity


@dataclass
class AttemptResult:
    """One run of one fixture, judged."""

    attempt: int
    status: str
    verdicts: list[Verdict] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    error: str | None = None
    transcript: Transcript | None = None

    def transcript_name(self, fixture_id: str, repeat: int) -> str:
        return f"{fixture_id}.json" if repeat == 1 else f"{fixture_id}.{self.attempt}.json"

    def to_dict(self, fixture_id: str, repeat: int) -> dict[str, Any]:
        return {
            "attempt": self.attempt,
            "status": self.status,
            "error": self.error,
            "findings": [asdict(f) for f in self.findings],
            "verdicts": [asdict(v) for v in self.verdicts],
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
        return sum(1 for a in self.attempts if a.status == "pass")

    @property
    def status(self) -> str:
        """pass if enough attempts passed, else the most severe non-pass status seen."""
        if self.passes >= self.min_pass_rate * len(self.attempts):
            return "pass"
        return max((a.status for a in self.attempts), key=STATUS_ORDER.index)

    def to_dict(self) -> dict[str, Any]:
        repeat = len(self.attempts)
        return {
            "id": self.fixture_id,
            "title": self.title,
            "status": self.status,
            "passes": self.passes,
            "attempts": repeat,
            "min_pass_rate": self.min_pass_rate,
            "runs": [a.to_dict(self.fixture_id, repeat) for a in self.attempts],
        }


def decide_status(verdicts: list[Verdict], findings: list[Finding], error: str | None) -> str:
    if error:
        return "error"
    if findings:
        return "finding"
    return "pass" if all(v.passed or v.skipped for v in verdicts) else "fail"


def build_report(results: list[FixtureResult], agent: str, judges: list[str], repeat: int = 1) -> dict[str, Any]:
    ordered = sorted(results, key=lambda r: r.fixture_id)
    summary = {status: sum(1 for r in ordered if r.status == status) for status in STATUS_ORDER}
    summary["total"] = len(ordered)
    return {
        "tool": f"agent-eval-skeleton {__version__}",
        "agent": agent,
        "judges": judges,
        "repeat": repeat,
        "summary": summary,
        "fixtures": [r.to_dict() for r in ordered],
    }


def _run_lines(run: dict[str, Any]) -> list[str]:
    lines = []
    if run["error"]:
        lines.append(f"- error: {run['error']}")
    for finding in run["findings"]:
        lines.append(f"- finding `{finding['kind']}`: {finding['detail']}")
    for verdict in run["verdicts"]:
        if verdict["skipped"]:
            lines.append(f"- judge `{verdict['judge']}` skipped: {verdict['note']}")
            continue
        for check in verdict["checks"]:
            box = "x" if check["passed"] else " "
            lines.append(f"- [{box}] `{verdict['judge']}` {check['name']} — {check['detail']}")
    return lines


def render_markdown(report: dict[str, Any]) -> str:
    s, repeat = report["summary"], report["repeat"]
    header = f"Agent: `{report['agent']}` · Judges: {', '.join(report['judges'])}"
    if repeat > 1:
        header += f" · Attempts per fixture: {repeat}"
    lines = [
        "# Agent eval report", "", header, "",
        f"**{s['total']} fixtures: {s['pass']} pass, {s['fail']} fail, "
        f"{s['finding']} finding, {s['error']} error**", "",
        "| Fixture | Status | Checks | Notes |", "|---|---|---|---|",
    ]
    for fx in report["fixtures"]:
        checks = [c for run in fx["runs"] for v in run["verdicts"] for c in v["checks"]]
        passed = sum(1 for c in checks if c["passed"])
        notes: list[str] = []
        for run in fx["runs"]:
            failed = [c["name"] for v in run["verdicts"] for c in v["checks"] if not c["passed"]]
            # A finding explains the failed checks downstream of it; show one or the other.
            for note in [f"{f['kind']}: {f['detail']}" for f in run["findings"]] or failed:
                if note not in notes:
                    notes.append(note)
            if run["error"] and run["error"] not in notes:
                notes.append(run["error"])
        status = fx["status"] if repeat == 1 else f"{fx['status']} ({fx['passes']}/{fx['attempts']})"
        lines.append(f"| {fx['id']} | {status} | {passed}/{len(checks)} | {'; '.join(notes)} |")
    lines += ["", "## Details", ""]
    for fx in report["fixtures"]:
        lines += [f"### {fx['id']} — {fx['status']}", "", f"{fx['title']}", ""]
        if repeat == 1:
            lines += _run_lines(fx["runs"][0])
        else:
            lines.append(f"{fx['passes']}/{fx['attempts']} attempts passed "
                         f"(min_pass_rate {fx['min_pass_rate']})")
            for run in fx["runs"]:
                lines += ["", f"#### attempt {run['attempt']} — {run['status']}", ""] + _run_lines(run)
        lines.append("")
    return "\n".join(lines)


def write_report(out_dir: Path, report: dict[str, Any], results: list[FixtureResult]) -> None:
    """Write report.json, report.md and one transcript file per attempt."""
    (out_dir / "transcripts").mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", "utf-8")
    (out_dir / "report.md").write_text(render_markdown(report), "utf-8")
    for result in results:
        for attempt in result.attempts:
            if attempt.transcript is None:
                continue
            path = out_dir / "transcripts" / attempt.transcript_name(result.fixture_id, len(result.attempts))
            path.write_text(json.dumps(attempt.transcript.to_dict(), indent=2, sort_keys=True) + "\n", "utf-8")
