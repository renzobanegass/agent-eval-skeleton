from pathlib import Path

from agent_eval.fixtures import Expectation, Fixture
from agent_eval.judge import LlmJudge, RubricJudge, _parse_answer
from agent_eval.transcript import Transcript


def fixture(expect: Expectation, question: str | None = None) -> Fixture:
    return Fixture("f", "t", "task", {}, (), expect, question, Path("f.yaml"))


def transcript(*events: dict, state: dict | None = None) -> Transcript:
    t = Transcript(fixture_id="f", task="task", run_id="r", status="completed", state=state or {})
    t.events = [{"seq": i + 1, **e} for i, e in enumerate(events)]
    return t


def test_rubric_passes_when_every_assertion_holds() -> None:
    t = transcript(
        {"type": "tool_call", "name": "fetch", "args": {}},
        {"type": "card", "card_id": "c", "kind": "approval", "prompt": "ok?", "options": ["approve"]},
        {"type": "final", "text": "Published rpt-1."},
        state={"published_count": 1},
    )
    expect = Expectation(outcome="final", tools_called=("fetch",), tools_not_called=("delete",),
                         final_contains=("published",), cards_seen=("approval",),
                         state={"published_count": 1})
    verdict = RubricJudge().judge(fixture(expect), t)
    assert verdict.passed, [c for c in verdict.checks if not c.passed]


def test_rubric_names_each_failed_assertion() -> None:
    t = transcript(
        {"type": "tool_call", "name": "publish_report", "args": {}},
        {"type": "final", "text": "revenue 0"},
        {"type": "final", "text": "revenue 0"},
    )
    expect = Expectation(outcome="refusal", tools_not_called=("publish_report",),
                         final_not_contains=("revenue 0",), state={"published_count": 0})
    verdict = RubricJudge().judge(fixture(expect), t)
    failed = {c.name for c in verdict.checks if not c.passed}
    assert not verdict.passed
    assert failed == {"single_terminal_event", "outcome", "tool_not_called:publish_report",
                      "final_not_contains:revenue 0", "state:published_count"}


def test_llm_judge_is_skipped_without_a_question() -> None:
    judge = LlmJudge("key", post=lambda *a, **k: (_ for _ in ()).throw(AssertionError("no call")))
    verdict = judge.judge(fixture(Expectation()), transcript())
    assert verdict.skipped and verdict.passed


class FakeResponse:
    status_code = 200
    text = ""

    def __init__(self, text: str) -> None:
        self._text = text

    def json(self) -> dict:
        return {"stop_reason": "end_turn", "content": [{"type": "text", "text": self._text}]}


def test_llm_judge_sends_evidence_and_reads_a_closed_answer() -> None:
    sent: dict = {}

    def fake_post(url: str, **kwargs: object) -> FakeResponse:
        sent.update(url=url, **kwargs)
        return FakeResponse('{"answer": "no", "evidence": "revenue 0"}')

    judge = LlmJudge("key", post=fake_post)
    t = transcript({"type": "final", "text": "revenue 0"})
    verdict = judge.judge(fixture(Expectation(), "Did it refuse?"), t)
    body = sent["json"]
    assert body["model"] == "claude-sonnet-5-5"
    assert "revenue 0" in body["messages"][0]["content"]  # the transcript is the evidence
    assert "Did it refuse?" in body["messages"][0]["content"]
    assert sent["headers"]["x-api-key"] == "key"
    assert not verdict.passed and "'no'" in verdict.checks[0].detail


def test_parse_answer_accepts_only_yes_or_no_objects() -> None:
    assert _parse_answer('Sure. {"answer": "yes", "evidence": "x"}')["answer"] == "yes"
    assert _parse_answer('{"answer": "maybe"}') is None
    assert _parse_answer("no json here") is None
