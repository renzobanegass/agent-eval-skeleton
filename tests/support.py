"""Test helpers shared across test modules."""

from __future__ import annotations

from agent_eval.contract import contract_checks

from agent_eval.fixtures import Fixture
from agent_eval.judge import Check, Verdict
from agent_eval.transcript import Transcript


class ContractJudge:
    """Runs the contract checks as their own judge.

    Pre-merge helper: once the rubric judge lists the contract checks itself
    (stream B), tests can drop this and keep `RubricJudge()` alone.
    """

    name = "contract"

    def judge(self, fixture: Fixture, transcript: Transcript) -> Verdict:
        checks = [Check(c.name, c.passed, c.detail) for c in contract_checks(transcript, fixture)]
        return Verdict(self.name, all(c.passed for c in checks), checks)
