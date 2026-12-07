"""Probe 6: `agent-eval doctor` over HTTP against each example, one row per probe."""

from __future__ import annotations

from agent_eval.client import HttpAgent
from agent_eval.doctor import run_doctor
from benchmarks.frameworks._common import FRAMEWORKS, LABELS, Table, http_server


def _statuses(url: str) -> dict[str, str]:
    report = run_doctor(HttpAgent(url), timeout=20)
    statuses: dict[str, str] = {}
    for line in report.lines:
        status, rest = line.split(None, 1)
        name = rest.split(" — ", 1)[0].strip()
        statuses[name] = status
    return statuses


def run() -> list[Table]:
    table = Table(
        "6. `agent-eval doctor` over HTTP",
        ["Probe", *(LABELS[f] for f in FRAMEWORKS)],
        note=(
            "Each example runs on its own `serve_http` server on a free port; the doctor task "
            "(`doctor: emit one approval card then finish`) is understood by all five stand-in models "
            "(the Claude Agent SDK column runs on the fake `claude`). Every probe is answered by the "
            "adapter kit, which is why the columns are identical: the frameworks are not involved in "
            "anything the doctor measures except producing the card."
        ),
    )
    results: dict[str, dict[str, str]] = {}
    for framework in FRAMEWORKS:
        with http_server(framework) as url:
            results[framework] = _statuses(url)
    names: list[str] = []
    for statuses in results.values():
        for name in statuses:
            if name not in names:
                names.append(name)
    for name in names:
        table.rows.append([name, *(results[f].get(name, "-") for f in FRAMEWORKS)])
    table.rows.append(["**probes**", *(len(results[f]) for f in FRAMEWORKS)])
    return [table]
