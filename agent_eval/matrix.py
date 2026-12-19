"""Named HTTP targets and deterministic cross-target summaries."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from agent_eval import usage
from agent_eval.report import STATUS_ORDER


class MatrixError(ValueError):
    """An invalid endpoint matrix configuration."""


def parse_targets(values: list[str]) -> dict[str, tuple[str, str]]:
    """Validate all targets before running any, returning name to URL and bearer token."""
    targets: dict[str, tuple[str, str]] = {}
    token_vars: set[str] = set()
    for value in values:
        name, sep, url = value.partition("=")
        if not sep or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name):
            raise MatrixError(
                "expected --target NAME=URL with an alphanumeric name (hyphens and underscores allowed)"
            )
        variable = f"AGENT_EVAL_TOKEN_{name.upper().replace('-', '_')}"
        if variable in token_vars:
            raise MatrixError(f"duplicate target name or token variable: {name}")
        try:
            parsed = urlsplit(url)
            valid = (
                parsed.scheme in {"http", "https"}
                and parsed.hostname
                and parsed.port != 0
                and parsed.username is None
                and not parsed.query
                and not parsed.fragment
                and not any(c.isspace() or ord(c) < 32 for c in url)
            )
        except ValueError:
            valid = False
        if not valid:
            raise MatrixError(f"{name}: expected an HTTP(S) base URL without credentials, query or fragment")
        token = os.environ.get(variable, "")
        if token and not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token):
            raise MatrixError(f"{variable} must contain a bearer token")
        token_vars.add(variable)
        targets[name] = (url, token)
    return dict(sorted(targets.items()))


def write_matrix(directory: Path, reports: dict[str, dict[str, Any]]) -> None:
    """Write matrix.json and matrix.md from the standard per-target reports."""
    targets = sorted(reports)
    fixtures: dict[str, dict[str, str]] = {}
    summaries = {}
    for name in targets:
        report = reports[name]
        summaries[name] = {
            "report": f"{name}/report.json",
            "summary": report["summary"],
            "metrics": report.get("metrics", {}),
        }
        for fixture in report["fixtures"]:
            fixtures.setdefault(fixture["id"], {})[name] = fixture["status"]

    lines = [
        "# Endpoint matrix",
        "",
        "| Fixture | " + " | ".join(targets) + " |",
        "|---|" + "---|" * len(targets),
    ]
    for fixture_id, statuses in sorted(fixtures.items()):
        lines.append(f"| {fixture_id} | " + " | ".join(statuses[name] for name in targets) + " |")
    columns = (*STATUS_ORDER, "total")
    lines += [
        "",
        "## Target summaries",
        "",
        "| Target | " + " | ".join(columns) + " |",
        "|---|" + "---|" * len(columns),
    ]
    for name in targets:
        counts = summaries[name]["summary"]
        lines.append(
            f"| [{name}]({name}/report.md) | " + " | ".join(str(counts[key]) for key in columns) + " |"
        )

    lines += [
        "",
        "## Cost and latency",
        "",
        "| Target | " + " | ".join(usage.HEADERS) + " |",
        "|---|" + "---|" * len(usage.HEADERS),
    ]
    for name in targets:
        lines.append(f"| {name} | " + " | ".join(usage.cells(reports[name])) + " |")
    directory.mkdir(parents=True, exist_ok=True)
    payload = {"targets": summaries, "fixtures": fixtures}
    (directory / "matrix.json").write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", "utf-8")
    (directory / "matrix.md").write_text("\n".join(lines) + "\n", "utf-8")
