"""Offline HTML views of saved, redacted reports and transcripts."""

from __future__ import annotations

from html import escape
from pathlib import Path
from typing import Any

from agent_eval import usage
from agent_eval.artifacts import _child, _read, saved_transcript
from agent_eval.report import (
    STATUS_ORDER,
    format_identity,
    format_pass_k,
    format_review,
    format_tool_calls,
    summary_line,
)
from agent_eval.transcript import as_text

Record = dict[str, Any]

_HEAD = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Agent eval report</title>
<style>
:root {color-scheme:light dark; --line:#ced7e1; --link:#165599; --good:#107044;
       --bad:#b02132; --warn:#885200; --tint:#f2f6fa}
@media (prefers-color-scheme:dark) {
  :root {--line:#485362; --link:#8dcaff; --good:#79e6ae;
         --bad:#ff939a; --warn:#ffd184; --tint:#232d38}
}
body {max-width:68rem; margin:auto; padding:1rem 4%; font:1rem/1.55 system-ui; overflow-wrap:anywhere}
a {color:var(--link); text-underline-offset:.2em}
h1,h2,h3,p {margin:.75rem 0}
section {margin:2rem 0}
div {overflow-x:auto; margin:1.5rem 0}
table {width:100%; border-collapse:collapse; text-align:left; overflow-wrap:normal}
th,td {padding:.7rem; border-bottom:1px solid var(--line); vertical-align:top}
thead,summary:hover {background:var(--tint)}
.pass {color:var(--good)}
.fail,.error {color:var(--bad)}
.partial,.blocked {color:var(--warn)}
details {border:1px solid var(--line); border-radius:.5rem; margin:.75rem 0; padding:0 1rem}
summary {cursor:pointer; padding:1rem; margin:0 -1rem; font-weight:600}
:target {outline:2px solid var(--link); outline-offset:3px}
ol {padding-left:1.75rem}
ol li {padding:0 0 1rem 1rem; border-left:2px solid var(--line)}
pre {white-space:pre-wrap; margin:.25rem 0; font:inherit}
code {white-space:pre-wrap}
</style></head><body><main>
<h1 id="top">Agent eval report</h1>"""


def _text(value: Any) -> str:
    return escape(as_text(value))


def _badge(status: str) -> str:
    style = status if status in STATUS_ORDER else ""
    return f'<strong class="{style}">{_text(status)}</strong>'


def _table(headers: list[str], rows: list[str]) -> str:
    headings = "".join(f"<th>{header}</th>" for header in headers)
    return f"<div><table><thead><tr>{headings}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"


def _timeline(directory: Path, reference: str) -> str:
    transcript = saved_transcript(directory, reference)
    if transcript is None:
        return "<p>No saved transcript.</p>"
    items = [f"<li><b>User task</b><pre>{_text(transcript['task'])}</pre></li>"]
    answers = iter(transcript.get("answers", []))
    answer = next(answers, None)
    for event in transcript["events"]:
        kind = event["type"]
        label = _text(kind.replace("_", " ").capitalize())
        if kind in ("tool_call", "tool_result"):
            label += f" · {_text(event.get('name'))}"
            if "status" in event:
                label += f" · {_text(event['status'])}"
            body = f"<code>{_text(event.get('args' if kind == 'tool_call' else 'output'))}</code>"
        elif kind == "card":
            label += f" · {_text(event.get('kind'))}"
            body = _text(event.get("prompt"))
            if event.get("options"):
                body += "\nOptions: " + _text(event["options"])
        elif "text" in event:
            body = _text(event["text"])
        else:
            body = _text({k: v for k, v in event.items() if k not in ("type", "seq")})
        items.append(f"<li><b>{label}</b><pre>{body}</pre></li>")
        if kind == "card" and answer and answer["card_id"] == event["card_id"]:
            items.append(f"<li><b>Scripted answer</b><pre>{_text(answer['choice'])}</pre></li>")
            answer = next(answers, None)
    return "<ol>" + "".join(items) + "</ol>"


def _attempt(directory: Path, run: Record) -> str:
    findings = [f"<b>{_text(f['kind'])}</b> — {_text(f['detail'])}" for f in run["findings"]]
    if run["error"]:
        findings.insert(0, _text(run["error"]))
    verdicts = []
    for verdict in run["verdicts"]:
        status = "skipped" if verdict["skipped"] else "pass" if verdict["passed"] else "fail"
        if verdict.get("blocked_by"):
            status = "blocked"
            findings.append("Missing capabilities: " + _text(", ".join(verdict["blocked_by"])))
        verdicts.append(
            f"<p><b>{_text(verdict['judge'])}</b> · {_badge(status)} {_text(verdict['note'])}</p>"
        )
        passed = []
        for check in verdict["checks"]:
            detail = f"<code>{_text(check['name'])}</code> — {_text(check['detail'])}"
            if not check["passed"]:
                findings.append(f"{detail} ({_text(check['severity'])})")
            if check["name"] == "judge_question":
                verdicts.append(f"<blockquote>{detail}</blockquote>")
            elif check["passed"]:
                passed.append(f"<li>{detail}</li>")
        if passed:
            verdicts.append(
                f"<details><summary>{len(passed)} passed checks</summary><ul>{''.join(passed)}</ul></details>"
            )
    issues = "".join(f"<li>{finding}</li>" for finding in findings)
    return (
        f"<h3>Attempt {_text(run['attempt'])} · {_badge(run['status'])}</h3>"
        + f"<p>{escape(usage.detail(run))}</p>"
        + ("<h4>Findings</h4><ul>" + issues + "</ul>" if issues else "<p>No findings.</p>")
        + "<h4>Transcript</h4>"
        + _timeline(directory, run["transcript"])
        + ("<h4>Judge verdicts</h4>" + "".join(verdicts) if verdicts else "")
    )


def _section(directory: Path, anchor: str, target: str = "") -> str:
    report = _read(_child(directory, "report.json"))
    identity = format_identity(report.get("identity") or {})
    date = report.get("date") or "Date not recorded"
    by_trace = report.get("source") == "traces"
    provenance = (
        f"Source: traces (file sha256 {_text(report['input_sha256'])})"
        if by_trace
        else f"{_text(identity)} · {_text(date)}"
    )
    parts = [
        f'<section id="{anchor}"><h2>{_text(target or report["agent"])}</h2>',
        f"<p>{provenance}</p>",
        f"<p><b>{escape(summary_line(report['summary']))}</b></p>",
    ]
    if source := report.get("regraded_from"):
        parts.append(f"<p>Regraded from report SHA-256 <code>{_text(source)}</code></p>")
    means = report.get("reliability", {}).get("mean_pass_k", {})
    if means:
        parts.append(f"<p>Mean across fixtures · {escape(format_pass_k(means))}</p>")
    keys = sorted(means, key=int)
    calls = "Tool calls" + (" (min/median/max)" if report["repeat"] > 1 else "")
    headers = ["Fixture", "Status", "Failed checks", calls, *(f"pass^{escape(k)}" for k in keys)]
    rows, details, labels = [], [], []
    for index, fx in enumerate(report["fixtures"]):
        label = _text(fx["id"])
        metric_label = label
        if by_trace:
            run = fx["runs"][0]
            trace_id = str(run["trace_id"])
            short = trace_id[:8] + "…" + trace_id[-4:] if len(trace_id) > 12 else trace_id
            metric_label = f"{_text(run['policy_id'])} · {_text(short)}"
            label = f'{_text(run["policy_id"])} · <span title="{_text(trace_id)}">{_text(short)}</span>'
        labels.append(metric_label)
        link = f"{anchor}-fixture-{index}"
        failed = sorted(
            {
                check["name"]
                for run in fx["runs"]
                for v in run["verdicts"]
                for check in v["checks"]
                if not check["passed"]
            }
        )
        status = _badge(fx["status"])
        if fx["attempts"] > 1:
            status += f" ({_text(fx['passes'])}/{_text(fx['attempts'])})"
        scores = "".join(f"<td>{fx['pass_k'][k]:.4f}</td>" for k in keys)
        rows.append(
            f'<tr><th><a href="#{link}">{label}</a></th><td>{status}</td>'
            f"<td>{escape(', '.join(failed)) or '—'}</td>"
            f"<td>{escape(format_tool_calls(fx))}</td>{scores}</tr>"
        )
        attempts = "".join(_attempt(directory, run) for run in fx["runs"])
        if "review" in fx:
            attempts = f"<p>{escape(format_review(fx['review']))}</p>{attempts}"
        details.append(
            f'<details id="{link}"><summary>{status} · {label} — {_text(fx["title"])}</summary>'
            f"{attempts}</details>"
        )
    measurements = [
        "<tr><th>" + label + "</th>" + "".join(f"<td>{cell}</td>" for cell in usage.cells(row)) + "</tr>"
        for label, row in zip([*labels, "All"], [*report["fixtures"], report], strict=True)
    ]
    return "\n".join(
        [
            *parts,
            _table(headers, rows),
            "<h3>Cost and latency</h3>",
            _table(["Fixture", *usage.HEADERS], measurements),
            *details,
            '<a href="#top">Back to top</a></section>',
        ]
    )


def _matrix(directory: Path) -> str:
    matrix = _read(_child(directory, "matrix.json"))
    links = {name: f"target-{i}" for i, name in enumerate(sorted(matrix["targets"]))}
    headers = ["Fixture", *(f'<a href="#{link}">{escape(name)}</a>' for name, link in links.items())]
    rows = []
    for fixture, statuses in sorted(matrix["fixtures"].items()):
        cells = "".join(
            f'<td><a href="#{link}">{_badge(statuses[name])}</a></td>' for name, link in links.items()
        )
        rows.append(f"<tr><th>{escape(fixture)}</th>{cells}</tr>")
    sections = [_section(_child(directory, name), link, name) for name, link in links.items()]
    return "\n".join(["<h2>Endpoint matrix</h2>", _table(headers, rows), *sections])


def write_html(directory: Path, out: Path | None = None, *, matrix: bool | None = None) -> Path:
    """Render only the files saved by write_report and write_matrix."""
    if matrix is None:
        matrix = (directory / "matrix.json").is_file()
    body = _matrix(directory) if matrix else _section(directory, "run")
    path = out or directory / "report.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{_HEAD}\n{body}\n</main></body></html>\n", encoding="utf-8", newline="\n")
    return path
