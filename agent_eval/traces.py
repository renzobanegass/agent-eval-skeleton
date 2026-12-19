"""Grade recorded traces without assuming the live protocol was exercised."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from agent_eval.contract import false_done
from agent_eval.fixtures import Fixture
from agent_eval.judge import Check, Judge, RubricJudge, credential_check, judge_configuration
from agent_eval.regrade import load_transcript
from agent_eval.report import FixtureResult, build_report
from agent_eval.runner import grade_attempt
from agent_eval.trace_import import attribute_hash
from agent_eval.transcript import Transcript
from agent_eval.usage import Prices, aggregate


class _TraceRubric(RubricJudge):
    def __init__(self, credential_error: str | None, canaries: tuple[str, ...]):
        self.canaries = canaries
        self.credential_error = credential_error

    def _base_checks(self, fixture: Fixture, transcript: Transcript) -> list[Check]:
        leak = credential_check(transcript, self.canaries)
        if self.credential_error:
            detail = self.credential_error + ("" if leak.passed else "; " + leak.detail)
            leak = Check(leak.name, False, detail)
        checks = [leak]
        if claim := false_done(transcript, fixture):
            checks.append(Check(claim.name, claim.passed, claim.detail))
        return checks


def _matches(fixture: Fixture, task: str, attrs: set[str]) -> bool:
    rule = fixture.match
    if rule is None:
        return True
    if "user_regex" in rule:
        return bool(task and re.search(rule["user_regex"], task))
    return attribute_hash(rule["attribute"], rule["equals"]) in attrs


def _offline_case(policy: Fixture, key: str) -> tuple[Fixture, list[str]]:
    unavailable = [
        "replay_stable",
        "retry_idempotent",
        "idempotent_start",
        "retry_conflicting_rejected",
        "bindings_used",
        "single_pending_card",
        "cards_resolved",
        "duplicate_delivery",
        "status_consistent",
    ]
    expect = policy.expect
    unavailable.extend(f"state:{k}" for k in sorted(expect.state))
    if policy.verify:
        unavailable.append("verify")
    return replace(
        policy, id=f"{policy.id}-{key}", expect=replace(expect, state={}), faults=(), transport_faults=()
    ), unavailable


def grade_traces(
    directory: Path, fixtures: list[Fixture], judges: list[Judge], prices: Prices | None = None
) -> tuple[dict[str, Any], list[FixtureResult], list[Fixture]]:
    """Produce one standard, single-attempt report row per matching policy and trace."""
    manifest = json.loads((directory / "import.json").read_bytes())
    # The same trace can reach several model judges and transcript files.
    # Scrub every known canary there, but score each policy only on its own.
    canaries = tuple(sorted({value for f in fixtures for value in f.canaries}))
    cases = []
    results = []
    metadata = {}
    trace_keys = {}
    unmatched = []
    for record in manifest["traces"]:
        key = record["key"]
        if not re.fullmatch("[0-9a-f]{64}", key):
            raise ValueError("invalid trace key")
        transcript = load_transcript(directory / "transcripts" / f"{key}.json", key)
        attrs = set(record["attributes"])
        matched = [f for f in fixtures if _matches(f, transcript.task, attrs)]
        if not matched:
            unmatched.append(record["trace_id"])
        for policy in matched:
            case, unavailable = _offline_case(policy, key)
            cases.append(case)
            evidence = replace(transcript, fixture_id=case.id)
            rubric = _TraceRubric(record["credential_error"], policy.canaries)
            attempt = grade_attempt(replace(case, canaries=canaries), evidence, [rubric, *judges[1:]], 1)
            results.append(FixtureResult(case.id, case.title, attempts=[attempt]))
            trace_keys[case.id] = key
            metadata[case.id] = {
                "policy_id": policy.id,
                "trace_id": record["trace_id"],
                "not_applicable": unavailable,
                "import_warnings": record["warnings"],
            }
    if not results:
        raise ValueError("no traces matched a fixture")
    report = build_report(
        results,
        "traces",
        [j.name for j in judges],
        1,
        fixtures=cases,
        prices=prices,
        trial_config={"judges": [judge_configuration(j) for j in judges]},
    )
    report.update(source="traces", input_sha256=manifest["input_sha256"], unmatched=unmatched)
    # A trace may match several policies. Charge it once, counting it as
    # passing only if it passed every policy applied to it.
    unique: dict[str, dict[str, Any]] = {}
    for row in report["fixtures"]:
        run = row["runs"][0]
        run.update(metadata[row["id"]])
        key = trace_keys[row["id"]]
        if key not in unique or run["status"] != "pass":
            unique[key] = run
    report["metrics"] = aggregate(list(unique.values()))
    return report, results, [replace(case, canaries=canaries) for case in cases]
