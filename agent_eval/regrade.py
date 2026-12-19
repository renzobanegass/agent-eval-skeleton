"""Reapply judges to a report's saved evidence."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from agent_eval.fixtures import Fixture
from agent_eval.judge import Judge, judge_configuration
from agent_eval.report import FixtureResult, build_report, transcript_name
from agent_eval.runner import grade_attempt
from agent_eval.transcript import Finding, Transcript
from agent_eval.usage import Prices, validate_prices


class RegradeError(ValueError):
    """A source report or transcript cannot safely be regraded."""


def load_transcript(path: Path, fixture_id: str) -> Transcript:
    """Read a saved transcript and check its identity and structure."""
    try:
        data = json.loads(path.read_bytes())
        if not isinstance(data, dict) or data.get("fixture_id") != fixture_id:
            raise ValueError("fixture id does not match")
        if not isinstance(data.get("task"), str):
            raise ValueError("missing task")
        for key in ("events", "answers", "retries", "injections", "findings", "replay"):
            items = data.get(key, [] if key not in {"events", "findings"} else None)
            if key == "replay" and items is None:
                continue
            if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                raise ValueError(f"{key} must contain a list of objects")
        for key in ("state", "identity", "health", "usage"):
            if not isinstance(data.get(key, {}), dict):
                raise ValueError(f"{key} must be an object")
        data["findings"] = [Finding(**finding) for finding in data["findings"]]
        return Transcript(**data)
    except FileNotFoundError as exc:
        raise RegradeError(f"missing transcript: {path}") from exc
    except (ValueError, TypeError, OSError) as exc:
        raise RegradeError(f"invalid transcript {path}: {exc}") from exc


def _read_attempts(
    directory: Path, source: dict[str, Any], fixtures: list[Fixture], repeat: int
) -> list[tuple[Fixture, list[Transcript]]]:
    records = {record["id"]: record for record in source["fixtures"]}
    missing = sorted({fixture.id for fixture in fixtures} - records.keys())
    if missing:
        raise RegradeError(
            f"missing transcripts for fixtures absent from source report: {', '.join(missing)}"
        )
    if extras := sorted(records.keys() - {fixture.id for fixture in fixtures}):
        raise RegradeError(f"fixtures missing from --fixtures: {', '.join(extras)}")

    saved = []
    for fixture in fixtures:
        if fixture.expect.review or fixture.expect.mutation:
            raise RegradeError(f"{fixture.id}: review and mutation require a live --workspace fresh run")
        record = records[fixture.id]
        if (
            record.get("sha256") != fixture.sha256
            and record.get("execution_sha256") != fixture.execution_sha256
        ):
            if not record.get("execution_sha256"):
                raise RegradeError(f"{fixture.id}: fixture hash changed and source has no execution hash")
            raise RegradeError(f"{fixture.id}: fixture task, context, cards, faults or canaries changed")
        runs = record["runs"]
        if [run["attempt"] for run in runs] != list(range(1, repeat + 1)):
            raise RegradeError(f"{fixture.id}: source report has inconsistent attempts")
        transcripts = [
            load_transcript(directory / "transcripts" / transcript_name(fixture.id, repeat, n), fixture.id)
            for n in range(1, repeat + 1)
        ]
        saved.append((fixture, transcripts))
    return saved


def regrade(
    directory: Path, fixtures: list[Fixture], judges: list[Judge], prices: Prices | None = None
) -> tuple[dict[str, Any], list[FixtureResult]]:
    """Validate every saved attempt before judging and build a report with source provenance."""
    path = directory / "report.json"
    try:
        raw = path.read_bytes()
        source = json.loads(raw)
        if prices is None and "prices_usd_per_million" in source:
            prices = validate_prices(source["prices_usd_per_million"])
        repeat = source["repeat"]
        if type(repeat) is not int or repeat < 1:
            raise ValueError("repeat must be a positive integer")
        saved = _read_attempts(directory, source, fixtures, repeat)
        pass_k = tuple(sorted(int(k) for k in source.get("reliability", {}).get("mean_pass_k", {})))
        if any(not 1 <= k <= repeat for k in pass_k):
            raise ValueError("pass-k values must be between 1 and repeat")
    except RegradeError:
        raise
    except (KeyError, ValueError, TypeError, AttributeError, OSError) as exc:
        raise RegradeError(f"invalid source report {path}: {exc}") from exc

    results = [
        FixtureResult(
            fixture.id,
            fixture.title,
            fixture.min_pass_rate,
            [grade_attempt(fixture, transcript, judges, n) for n, transcript in enumerate(transcripts, 1)],
        )
        for fixture, transcripts in saved
    ]
    config = {**(source.get("trial_config") or {}), "judges": [judge_configuration(j) for j in judges]}
    report = build_report(
        results,
        source["agent"],
        [j.name for j in judges],
        repeat,
        fixtures=fixtures,
        prices=prices,
        trial_config=config,
        pass_k=pass_k,
    )
    report["regraded_from"] = hashlib.sha256(raw).hexdigest()
    report["identity"] = source.get("identity") or report["identity"]
    return report, results
