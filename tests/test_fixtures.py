from pathlib import Path

import pytest

from agent_eval.fixtures import FixtureError, load_fixture, load_fixtures

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_shipped_fixtures_load_and_are_sorted_by_id() -> None:
    fixtures = load_fixtures(FIXTURES)
    assert len(fixtures) == 7
    assert [f.id for f in fixtures] == sorted(f.id for f in fixtures)
    refusals = [f for f in fixtures if f.expect.outcome == "refusal"]
    assert len(refusals) >= 2


def test_card_binding_fields_are_parsed(tmp_path: Path) -> None:
    path = tmp_path / "f.yaml"
    path.write_text(
        "id: x\ntitle: t\ntask: do it\ncards:\n  - kind: choice\n    respond: a\n"
        "    prompt_contains: which\nexpect:\n  outcome: final\n  state: {n: 1}\n"
    )
    fixture = load_fixture(path)
    assert fixture.cards[0].kind == "choice"
    assert fixture.cards[0].prompt_contains == "which"
    assert fixture.expect.state == {"n": 1}
    assert fixture.judge_question is None


@pytest.mark.parametrize(
    "body, message",
    [
        ("id: x\ntitle: t\ntask: go\nexpect:\n  outcome: maybe\n", "outcome"),
        ("id: x\ntitle: t\ntask: go\ncards:\n  - kind: wink\n    respond: ok\n", "kind"),
        ("id: x\ntitle: t\ntask: go\nexpect:\n  tools_called: fetch\n", "list of strings"),
        ("id: x\ntitle: t\ntask: go\nbogus: 1\n", "unknown keys"),
        ("id: ''\ntitle: t\ntask: go\n", "'id'"),
    ],
)
def test_malformed_fixtures_are_rejected(tmp_path: Path, body: str, message: str) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text(body)
    with pytest.raises(FixtureError, match=message):
        load_fixture(path)


def test_duplicate_ids_are_rejected(tmp_path: Path) -> None:
    for name in ("a.yaml", "b.yaml"):
        (tmp_path / name).write_text("id: same\ntitle: t\ntask: go\n")
    with pytest.raises(FixtureError, match="duplicate"):
        load_fixtures(tmp_path)
