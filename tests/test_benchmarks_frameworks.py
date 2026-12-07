"""The framework probes reproduce the committed numbers, and the findings page quotes them.

`python -m benchmarks.frameworks.run_all --check` must agree with
`benchmarks/frameworks/results.md`, and every table in that file must appear
verbatim in `docs/findings/frameworks-2026-12.md`, so neither can rot silently.
Needs all five framework extras; skipped otherwise.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("pydantic_ai")
pytest.importorskip("langgraph")
pytest.importorskip("agents")
pytest.importorskip("crewai")
pytest.importorskip("claude_agent_sdk")

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "benchmarks" / "frameworks" / "results.md"
FINDINGS = ROOT / "docs" / "findings" / "frameworks-2026-12.md"
MODEL_VARS = (
    "PYDANTIC_AI_MODEL",
    "LANGGRAPH_MODEL",
    "LANGGRAPH_MISSING_CAPABILITY",
    "OPENAI_AGENTS_MODEL",
    "OPENAI_AGENTS_MISSING_CAPABILITY",
    "CREWAI_AGENT_MODEL",
    "CREWAI_AGENT_MISSING_CAPABILITY",
    "CREWAI_AGENT_REVIEW",
    "CLAUDE_AGENT_SDK_AGENT_CLI",  # unset: the probes run the fake `claude`, never the real one
    "CLAUDE_AGENT_SDK_AGENT_MODEL",
    "CLAUDE_AGENT_SDK_AGENT_TOOLS",
    "CLAUDE_AGENT_SDK_AGENT_MISSING_CAPABILITY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
)
#: Five examples, one of them spawning a `claude` process per run: about 30 s on a laptop.
BUDGET_SECONDS = 90


def tables(markdown: str) -> list[str]:
    """Each contiguous block of `|` lines (one table) in the document."""
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in markdown.splitlines():
        if line.startswith("|"):
            current.append(line)
        elif current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    return ["\n".join(b) for b in blocks]


@pytest.mark.slow
def test_run_all_matches_the_committed_results_quickly() -> None:
    env = {k: v for k, v in os.environ.items() if k not in MODEL_VARS}
    env["PYDANTIC_AI_NO_BANNER"] = "1"
    started = time.monotonic()
    proc = subprocess.run(
        [sys.executable, "-m", "benchmarks.frameworks.run_all", "--check"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=BUDGET_SECONDS,
    )
    elapsed = time.monotonic() - started
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "results match" in proc.stdout, proc.stdout
    assert elapsed < BUDGET_SECONDS, f"the probes took {elapsed:.1f}s"


def test_findings_page_quotes_every_results_table_verbatim() -> None:
    results = RESULTS.read_text()
    findings = FINDINGS.read_text()
    blocks = tables(results)
    assert len(blocks) >= 14, f"expected the version table plus the probe tables, found {len(blocks)}"
    for block in blocks:
        assert block in findings, f"table missing or changed in {FINDINGS.name}:\n{block.splitlines()[0]}"
