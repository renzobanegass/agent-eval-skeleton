"""Deterministic JSON + Markdown reports, ordered by fixture id, free of timestamps."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from agent_eval import __version__
from agent_eval.judge import Verdict
from agent_eval.transcript import Finding, Transcript

STATUS_ORDER = ("pass", "fail", "finding", "error")


@dataclass
class FixtureResult:
    fixture_id: str
    title: str
    status: str
    verdicts: list[Verdict] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.fixture_id,
            "title": self.title,
            "status": self.status,
            "error": self.error,
            "findings": [asdict(f) for f in self.findings],
            "verdicts": [asdict(v) for v in self.verdicts],
            "transcript": f"transcripts/{self.fixture_id}.json",
        }


def decide_status(verdicts: list[Verdict], findings: list[Finding], error: str | None) -> str:
    if error:
        return "error"
    if findings:
        return "finding"
    return "pass" if all(v.passed or v.skipped for v in verdicts) else "fail"


def build_report(results: list[FixtureResult], agent_url: str, judges: list[str]) -> dict[str, Any]:
    ordered = sorted(results, key=lambda r: r.fixture_id)
    summary = {status: sum(1 for r in ordered if r.status == status) for status in STATUS_ORDER}
    summary["total"] = len(ordered)
    return {
        "tool": f"agent-eval-skeleton {__version__}",
        "agent_url": agent_url,
        "judges": judges,
        "summary": summary,
        "fixtures": [r.to_dict() for r in ordered],
    }


def render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        "# Agent eval report", "",
        f"Agent: `{report['agent_url']}` · Judges: {', '.join(report['judges'])}", "",
        f"**{s['total']} fixtures: {s['pass']} pass, {s['fail']} fail, "
        f"{s['finding']} finding, {s['error']} error**", "",
        "| Fixture | Status | Checks | Notes |", "|---|---|---|---|",
    ]
    for fx in report["fixtures"]:
        checks = [c for v in fx["verdicts"] for c in v["checks"]]
        passed = sum(1 for c in checks if c["passed"])
        failed = [c["name"] for c in checks if not c["passed"]]
        # A finding explains the failed checks downstream of it; show one or the other.
        notes = [f"{f['kind']}: {f['detail']}" for f in fx["findings"]] or failed
        if fx["error"]:
            notes.append(fx["error"])
        lines.append(f"| {fx['id']} | {fx['status']} | {passed}/{len(checks)} | {'; '.join(notes)} |")
    lines += ["", "## Details", ""]
    for fx in report["fixtures"]:
        lines += [f"### {fx['id']} — {fx['status']}", "", f"{fx['title']}", ""]
        if fx["error"]:
            lines.append(f"- error: {fx['error']}")
        for finding in fx["findings"]:
            lines.append(f"- finding `{finding['kind']}`: {finding['detail']}")
        for verdict in fx["verdicts"]:
            if verdict["skipped"]:
                lines.append(f"- judge `{verdict['judge']}` skipped: {verdict['note']}")
                continue
            for check in verdict["checks"]:
                box = "x" if check["passed"] else " "
                lines.append(f"- [{box}] `{verdict['judge']}` {check['name']} — {check['detail']}")
        lines.append("")
    return "\n".join(lines)


def write_report(out_dir: Path, report: dict[str, Any], transcripts: list[Transcript]) -> None:
    """Write report.json, report.md and one transcript file per fixture."""
    (out_dir / "transcripts").mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", "utf-8")
    (out_dir / "report.md").write_text(render_markdown(report), "utf-8")
    for transcript in transcripts:
        path = out_dir / "transcripts" / f"{transcript.fixture_id}.json"
        path.write_text(json.dumps(transcript.to_dict(), indent=2, sort_keys=True) + "\n", "utf-8")
