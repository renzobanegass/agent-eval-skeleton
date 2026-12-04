"""Drive one fixture against the agent: start, poll, answer bound cards, record, judge."""

from __future__ import annotations

import time
from dataclasses import dataclass

from agent_eval.client import AgentClient, AgentClientError
from agent_eval.fixtures import Fixture
from agent_eval.judge import Judge
from agent_eval.report import FixtureResult, decide_status
from agent_eval.simulated_user import SimulatedUser
from agent_eval.transcript import Finding, Transcript


@dataclass(frozen=True)
class RunOptions:
    timeout: float = 30.0
    poll_interval: float = 0.05


def record_run(client: AgentClient, fixture: Fixture, options: RunOptions) -> Transcript:
    """Run the fixture to completion (or to the first unexpected card) and record it."""
    transcript = Transcript(fixture_id=fixture.id, task=fixture.task)
    user = SimulatedUser(fixture.cards)
    try:
        run_id = client.start_run(fixture.task, fixture.context)
        transcript.run_id = run_id
        deadline = time.monotonic() + options.timeout
        seen = 0
        while True:
            events, done = client.events(run_id, after=seen)
            for event in events:
                transcript.events.append(event)
                seen = max(seen, int(event.get("seq", seen)))
                if event.get("type") == "card":
                    decision = user.decide(event)
                    if not decision.answered:
                        transcript.findings.append(Finding(
                            "unexpected_card",
                            f"{event.get('kind')} card {str(event.get('prompt', ''))!r} left unanswered: {decision.reason}",
                        ))
                        transcript.ended = "unexpected_card"
                        break
                    client.answer_card(run_id, str(event["card_id"]), decision.choice or "")
                    transcript.answers.append({"card_id": event["card_id"], "choice": decision.choice,
                                               "binding": decision.binding_index})
            if transcript.ended == "unexpected_card":
                break
            if done:
                transcript.ended = "done"
                break
            if time.monotonic() > deadline:
                transcript.findings.append(Finding("timeout", f"no terminal event within {options.timeout}s"))
                transcript.ended = "timeout"
                break
            time.sleep(options.poll_interval)
        final = client.run_state(run_id)
        transcript.status = str(final.get("status"))
        state = final.get("state", {})
        transcript.state = state if isinstance(state, dict) else {}
    except AgentClientError as exc:
        transcript.findings.append(Finding("agent_error", str(exc)))
        transcript.ended = "error"
    return transcript


def run_fixture(client: AgentClient, fixture: Fixture, judges: list[Judge],
                options: RunOptions) -> tuple[FixtureResult, Transcript]:
    transcript = record_run(client, fixture, options)
    error = next((f.detail for f in transcript.findings if f.kind == "agent_error"), None)
    verdicts = [judge.judge(fixture, transcript) for judge in judges] if not error else []
    findings = [f for f in transcript.findings if f.kind != "agent_error"]
    status = decide_status(verdicts, findings, error)
    return FixtureResult(fixture.id, fixture.title, status, verdicts, findings, error), transcript


def run_suite(client: AgentClient, fixtures: list[Fixture], judges: list[Judge],
              options: RunOptions = RunOptions()) -> tuple[list[FixtureResult], list[Transcript]]:
    results: list[FixtureResult] = []
    transcripts: list[Transcript] = []
    for fixture in fixtures:
        result, transcript = run_fixture(client, fixture, judges, options)
        results.append(result)
        transcripts.append(transcript)
    return results, transcripts
