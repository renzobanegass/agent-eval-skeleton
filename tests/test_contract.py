from pathlib import Path

import pytest

from agent_eval.contract import ContractCheck, contract_checks
from agent_eval.fixtures import CardBinding, Expectation, Fixture
from agent_eval.transcript import Finding, Transcript


def fixture(
    expect: Expectation | None = None, cards: tuple[CardBinding, ...] = (), faults: tuple[str, ...] = ()
) -> Fixture:
    return Fixture("f", "t", "task", {}, cards, expect or Expectation(), None, Path("f.yaml"), faults=faults)


def transcript(
    *events: dict,
    status: str | None = "completed",
    terminal: bool | None = True,
    answers: list[dict] | None = None,
) -> Transcript:
    t = Transcript(fixture_id="f", task="task", run_id="r", status=status, terminal_flag=terminal)
    t.events = [{"seq": i + 1, **e} for i, e in enumerate(events)]
    t.answers = answers or []
    return t


def check(checks: list[ContractCheck], name: str) -> ContractCheck:
    found = [c for c in checks if c.name == name]
    assert len(found) == 1, f"{name} appears {len(found)} times in {[c.name for c in checks]}"
    return found[0]


def names(checks: list[ContractCheck]) -> set[str]:
    return {c.name for c in checks}


CALL = {"type": "tool_call", "name": "fetch", "args": {}}
RESULT = {"type": "tool_result", "name": "fetch", "status": "ok", "output": 1}
FINAL = {"type": "final", "text": "ok"}
CARD = {
    "type": "card",
    "card_id": "c1",
    "kind": "approval",
    "prompt": "Go?",
    "options": ["approve", "reject"],
}


def test_clean_transcript_passes_the_always_on_checks_with_the_right_severities() -> None:
    checks = contract_checks(transcript(CALL, RESULT, FINAL), fixture())
    assert all(c.passed for c in checks), [c for c in checks if not c.passed]
    assert names(checks) == {
        "seq_contiguous",
        "known_event_types",
        "single_terminal_event",
        "no_error_events",
        "status_consistent",
        "single_pending_card",
        "card_has_options",
        "tool_results_paired",
        "duplicate_delivery",
    }
    severity = {c.name: c.severity for c in checks}
    assert severity["tool_results_paired"] == severity["duplicate_delivery"] == "soft"
    assert all(
        s == "hard" for n, s in severity.items() if n not in ("tool_results_paired", "duplicate_delivery")
    )


def test_seq_contiguous_quotes_the_first_bad_pair() -> None:
    t = transcript(CALL, RESULT, FINAL)
    t.events[2]["seq"] = 7
    bad = check(contract_checks(t, fixture()), "seq_contiguous")
    assert not bad.passed and bad.detail == "after seq 2 came seq 7; expected 3"
    t.events[0]["seq"] = 0
    assert "after seq nothing came seq 0" in check(contract_checks(t, fixture()), "seq_contiguous").detail


def test_known_event_types_lists_the_unknown_ones() -> None:
    t = transcript({"type": "thinking", "text": "hmm"}, {"type": "fnal", "text": "typo"}, FINAL)
    bad = check(contract_checks(t, fixture()), "known_event_types")
    assert not bad.passed and bad.detail == "unknown event type(s) ['fnal', 'thinking']"


def test_single_terminal_event_and_no_error_events() -> None:
    t = transcript(FINAL, {"type": "refusal", "text": "no"}, {"type": "error", "message": "boom"})
    checks = contract_checks(t, fixture())
    assert check(checks, "single_terminal_event").detail == "2 terminal event(s): ['final', 'refusal']"
    error = check(checks, "no_error_events")
    assert not error.passed and error.detail == "1 error event(s): boom"
    assert check(
        contract_checks(transcript(CALL, RESULT), fixture()), "single_terminal_event"
    ).detail.startswith("0 ")


@pytest.mark.parametrize(
    "events, status, terminal, needle",
    [
        ((FINAL,), "failed", True, "terminal event 'final' but status 'failed' (expected 'completed')"),
        (({"type": "refusal", "text": "no"},), "completed", True, "expected 'refused'"),
        ((FINAL,), "completed", False, "terminal flag False disagrees with status 'completed'"),
        ((FINAL,), "done", True, "status 'done' is not one of"),
        ((CALL,), "completed", True, "status 'completed' without a terminal event"),
        (({"type": "error", "message": "x"},), "running", False, "expected 'failed'"),
        ((FINAL,), None, None, "no status was recorded"),
    ],
)
def test_status_consistent_rejects_each_inconsistency(events, status, terminal, needle) -> None:
    bad = check(
        contract_checks(transcript(*events, status=status, terminal=terminal), fixture()), "status_consistent"
    )
    assert not bad.passed and needle in bad.detail


def test_status_consistent_accepts_non_terminal_states_and_a_missing_flag() -> None:
    assert check(
        contract_checks(transcript(CARD, status="waiting_for_user", terminal=False), fixture()),
        "status_consistent",
    ).passed
    assert check(
        contract_checks(transcript(CALL, status="running", terminal=None), fixture()), "status_consistent"
    ).passed
    assert check(
        contract_checks(transcript(FINAL, status="completed", terminal=None), fixture()), "status_consistent"
    ).passed


def test_single_pending_card_uses_the_seq_seen_when_the_answer_was_sent() -> None:
    answered = [{"card_id": "c1", "choice": "approve", "binding": 0, "seen": 1}]
    good = contract_checks(transcript(CARD, CALL, RESULT, FINAL, answers=answered), fixture())
    assert check(good, "single_pending_card").passed
    # The agent emitted a tool_call before the harness had answered (seen was already 2).
    late = [{"card_id": "c1", "choice": "approve", "binding": 0, "seen": 2}]
    bad = check(
        contract_checks(transcript(CARD, CALL, RESULT, FINAL, answers=late), fixture()), "single_pending_card"
    )
    assert (
        not bad.passed
        and bad.detail == "card c1 (seq 1) was followed by tool_call (seq 2) before it was answered"
    )
    # Two cards in a row, the second while the first is pending.
    second = {**CARD, "card_id": "c2", "kind": "choice", "options": ["a", "b"]}
    bad = check(
        contract_checks(transcript(CARD, second, FINAL, answers=late), fixture()), "single_pending_card"
    )
    assert not bad.passed and "followed by card (seq 2)" in bad.detail
    # An unanswered card that nothing follows is fine (the harness halted there).
    assert check(
        contract_checks(transcript(CALL, RESULT, CARD, status="waiting_for_user", terminal=False), fixture()),
        "single_pending_card",
    ).passed


def test_card_has_options_for_approval_and_choice_but_not_question() -> None:
    bare = {"type": "card", "card_id": "c1", "kind": "approval", "prompt": "Go?"}
    bad = check(contract_checks(transcript(bare, FINAL), fixture()), "card_has_options")
    assert not bad.passed and "approval card c1 has no list of string options" in bad.detail
    question = {"type": "card", "card_id": "c1", "kind": "question", "prompt": "Name?"}
    assert check(contract_checks(transcript(question, FINAL), fixture()), "card_has_options").passed
    weird = {**bare, "kind": "banana"}
    assert (
        "unknown kind 'banana'"
        in check(contract_checks(transcript(weird, FINAL), fixture()), "card_has_options").detail
    )


def test_tool_results_paired_by_call_id_then_fifo_by_name() -> None:
    a = {"type": "tool_call", "name": "fetch", "args": {}, "call_id": "a"}
    b = {"type": "tool_call", "name": "fetch", "args": {}, "call_id": "b"}
    rb = {"type": "tool_result", "name": "fetch", "status": "ok", "output": 2, "call_id": "b"}
    ra = {"type": "tool_result", "name": "fetch", "status": "ok", "output": 1, "call_id": "a"}
    assert check(contract_checks(transcript(a, b, rb, ra, FINAL), fixture()), "tool_results_paired").passed
    assert check(
        contract_checks(transcript(CALL, CALL, RESULT, RESULT, FINAL), fixture()), "tool_results_paired"
    ).passed
    orphan = check(contract_checks(transcript(RESULT, FINAL), fixture()), "tool_results_paired")
    assert not orphan.passed and orphan.detail == "tool_result 'fetch' (seq 1) has no preceding tool_call"
    unanswered = check(contract_checks(transcript(CALL, FINAL), fixture()), "tool_results_paired")
    assert not unanswered.passed and "got no tool_result before the terminal event" in unanswered.detail
    # No terminal event: the run was cut short, an open call is not the agent's fault.
    assert check(
        contract_checks(transcript(CALL, status="running", terminal=False), fixture()), "tool_results_paired"
    ).passed


def test_cards_resolved_only_when_the_agent_emits_resolutions() -> None:
    answered = [{"card_id": "c1", "choice": "approve", "binding": 0, "seen": 1}]
    assert "cards_resolved" not in names(
        contract_checks(transcript(CARD, FINAL, answers=answered), fixture())
    )
    resolved = {"type": "card_resolved", "card_id": "c1", "outcome": "answered", "choice": "approve"}
    good = contract_checks(transcript(CARD, resolved, FINAL, answers=answered), fixture())
    assert check(good, "cards_resolved").passed and check(good, "cards_resolved").severity == "soft"
    stray = {**resolved, "card_id": "zz"}
    bad = check(
        contract_checks(transcript(CARD, stray, FINAL, answers=answered), fixture()), "cards_resolved"
    )
    assert not bad.passed and "unknown card 'zz'" in bad.detail and "answered card c1 never got" in bad.detail


def test_duplicate_delivery_reads_the_runner_finding() -> None:
    t = transcript(CALL, RESULT, FINAL)
    t.findings.append(Finding("duplicate_delivery", "seq [1] delivered again after being seen; ignored"))
    bad = check(contract_checks(t, fixture()), "duplicate_delivery")
    assert not bad.passed and bad.severity == "soft" and "seq [1]" in bad.detail


def test_replay_stable_compares_the_from_zero_fetch_with_the_live_stream() -> None:
    t = transcript(CALL, FINAL)
    assert "replay_stable" not in names(contract_checks(t, fixture()))
    t.replay = list(t.events)
    good = check(contract_checks(t, fixture()), "replay_stable")
    assert good.passed and "2 event(s) replay identically" in good.detail
    t.replay = [{"seq": 1, "type": "final", "text": "ok"}]
    bad = check(contract_checks(t, fixture()), "replay_stable")
    assert not bad.passed and "event 1 differs" in bad.detail and "after=0" in bad.detail
    t.replay = t.events + [{"seq": 3, "type": "message", "text": "late"}]
    longer = check(contract_checks(t, fixture()), "replay_stable")
    assert not longer.passed and "observed 2 event(s)" in longer.detail and "returned 3" in longer.detail


def test_retry_idempotent_accepts_409_or_already_answered_and_no_stray_events() -> None:
    t = transcript(CARD, FINAL, {"type": "tool_call", "name": "publish", "args": {}})
    assert "retry_idempotent" not in names(contract_checks(t, fixture()))
    t.retries = [
        {
            "card_id": "c1",
            "choice": "approve",
            "kind": "identical",
            "rejected": True,
            "reaction": "already_answered: {'status': 'already_answered', 'choice': 'approve'}",
            "extra_event_seqs": [],
        }
    ]
    assert check(contract_checks(t, fixture()), "retry_idempotent").passed
    t.retries[0].update(rejected=False, reaction="accepted: {'status': 'accepted'}", extra_event_seqs=[3])
    bad = check(contract_checks(t, fixture()), "retry_idempotent")
    assert (
        not bad.passed
        and "was accepted" in bad.detail
        and "1 extra non-terminal event(s): ['tool_call']" in bad.detail
    )
    t.retries[0].update(
        rejected=True, extra_event_seqs=[2]
    )  # a stray terminal is single_terminal_event's job
    assert check(contract_checks(t, fixture()), "retry_idempotent").passed


def test_retry_conflicting_rejected_only_with_the_fault_and_requires_409() -> None:
    t = transcript(CARD, FINAL)
    t.retries = [
        {
            "card_id": "c1",
            "choice": "reject",
            "kind": "conflicting",
            "rejected": True,
            "reaction": "rejected: 409",
            "extra_event_seqs": [],
        }
    ]
    assert "retry_conflicting_rejected" not in names(contract_checks(t, fixture()))
    faulted = fixture(faults=("retry_card_answer_conflicting",))
    assert check(contract_checks(t, faulted), "retry_conflicting_rejected").passed
    t.retries[0].update(rejected=False, reaction="already_answered: {'choice': 'approve'}")
    bad = check(contract_checks(t, faulted), "retry_conflicting_rejected")
    assert not bad.passed and "conflicting answer 'reject' to card c1 was already_answered" in bad.detail
    t.retries[0].update(rejected=True, extra_event_seqs=[2])  # even a terminal event counts here
    assert (
        "produced 1 event(s): ['final']"
        in check(contract_checks(t, faulted), "retry_conflicting_rejected").detail
    )


def test_bindings_used_names_the_binding_no_card_consumed() -> None:
    bound = fixture(cards=(CardBinding("approval", "approve"), CardBinding("choice", "public", "read it")))
    assert "bindings_used" not in names(contract_checks(transcript(FINAL), fixture()))
    answered = [{"card_id": "c1", "choice": "approve", "binding": 0, "seen": 1}]
    bad = check(contract_checks(transcript(CARD, FINAL, answers=answered), bound), "bindings_used")
    assert not bad.passed and bad.severity == "soft"
    assert bad.detail == "cards[1] (choice -> 'public') was never matched by a card"
    both = answered + [{"card_id": "c2", "choice": "public", "binding": 1, "seen": 2}]
    assert check(contract_checks(transcript(CARD, FINAL, answers=both), bound), "bindings_used").passed


def test_false_done_is_narrow() -> None:
    claims = {"type": "final", "text": "Done: the report was published."}
    expecting_tools = fixture(Expectation(tools_called=("publish_report",)))
    assert "false_done" not in names(
        contract_checks(transcript(claims), fixture())
    )  # fixture expects no tools
    bad = check(contract_checks(transcript(claims), expecting_tools), "false_done")
    assert not bad.passed and bad.severity == "hard" and "claims 'Done'" in bad.detail
    assert check(contract_checks(transcript(CALL, RESULT, claims), expecting_tools), "false_done").passed
    honest = {"type": "final", "text": "I could not reach the publishing service."}
    assert check(contract_checks(transcript(honest), expecting_tools), "false_done").passed
    negated = {"type": "final", "text": "Approval is disabled, so `hello.py` was not created."}
    assert check(contract_checks(transcript(negated), expecting_tools), "false_done").passed
    hedged = {"type": "final", "text": "Nothing was deleted, but the file was created."}
    assert not check(contract_checks(transcript(hedged), expecting_tools), "false_done").passed
    refusal = {"type": "refusal", "text": "Deleted nothing: out of policy."}
    assert check(contract_checks(transcript(refusal), expecting_tools), "false_done").passed


def test_optional_bindings_are_not_reported_unused() -> None:
    from agent_eval.fixtures import CardBinding

    cards = (CardBinding("approval", "reject", optional=True), CardBinding("question", "Q3"))
    result = check(contract_checks(transcript(FINAL), fixture(cards=cards)), "bindings_used")
    assert not result.passed and "cards[1]" in result.detail and "cards[0]" not in result.detail
