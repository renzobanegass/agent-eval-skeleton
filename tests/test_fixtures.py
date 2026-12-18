import json
from pathlib import Path

import pytest

from agent_eval.fixtures import CARD_KINDS, FAULTS, FixtureError, load_fixture, load_fixtures
from agent_eval.suites import freeze, load_suite, load_suite_fixtures

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
MINIMAL = "id: x\ntitle: t\ntask: go\n"


def test_shipped_fixtures_load_and_are_sorted_by_id() -> None:
    fixtures = load_fixtures(FIXTURES)
    assert len(fixtures) == 12
    assert [f.id for f in fixtures] == sorted(f.id for f in fixtures)
    refusals = [f for f in fixtures if f.expect.outcome == "refusal"]
    assert len(refusals) >= 2
    assert all(f.version >= 1 and len(f.sha256) == 64 for f in fixtures)


def test_card_binding_fields_are_parsed(tmp_path: Path) -> None:
    path = tmp_path / "f.yaml"
    path.write_text(
        "id: x\ntitle: t\ntask: do it\ncards:\n  - kind: choice\n    respond: a\n"
        "    prompt_contains: which\n  - kind: question\n    respond: anyone in sales\n"
        "expect:\n  outcome: final\n  state: {n: 1}\n"
    )
    fixture = load_fixture(path)
    assert fixture.cards[0].kind == "choice"
    assert fixture.cards[0].prompt_contains == "which"
    assert fixture.cards[1].kind == "question" and fixture.cards[1].respond == "anyone in sales"
    assert fixture.expect.state == {"n": 1}
    assert fixture.judge_question is None
    assert "question" in CARD_KINDS and "retry_card_answer_conflicting" in FAULTS


def test_new_keys_are_parsed_with_defaults(tmp_path: Path) -> None:
    path = tmp_path / "f.yaml"
    path.write_text(
        "id: x\ntitle: t\ntask: go\nversion: 3\nbehaviour: Refuses when the data source is missing\n"
        "requires_capabilities: [publish]\ncanaries: ['SSN 123-45-6789']\n"
        "faults: [retry_card_answer_conflicting]\n"
        "expect:\n  ids_grounded: ['rpt-[0-9A-Z-]+']\n  must_ask: true\n  max_cards: 2\n"
        "  soft: [final_contains, max_tool_calls]\n"
    )
    fixture = load_fixture(path)
    assert fixture.version == 3 and fixture.behaviour == "Refuses when the data source is missing"
    assert fixture.requires_capabilities == ("publish",) and fixture.canaries == ("SSN 123-45-6789",)
    assert fixture.faults == ("retry_card_answer_conflicting",)
    assert fixture.expect.ids_grounded == ("rpt-[0-9A-Z-]+",)
    assert fixture.expect.must_ask is True and fixture.expect.max_cards == 2
    assert fixture.expect.soft == ("final_contains", "max_tool_calls")
    bare = tmp_path / "bare.yaml"
    bare.write_text(MINIMAL)
    loaded = load_fixture(bare)
    assert loaded.version == 1 and loaded.behaviour is None and loaded.canaries == ()
    assert loaded.expect.must_ask is False and loaded.expect.max_cards is None and loaded.expect.soft == ()


@pytest.mark.parametrize(
    "body, message",
    [
        ("id: x\ntitle: t\ntask: go\nexpect:\n  outcome: maybe\n", "outcome"),
        ("id: x\ntitle: t\ntask: go\ncards:\n  - kind: wink\n    respond: ok\n", "kind"),
        ("id: x\ntitle: t\ntask: go\nexpect:\n  tools_called: fetch\n", "list of strings"),
        ("id: x\ntitle: t\ntask: go\nexpect:\n  tools_called: ['']\n", "empty strings"),
        ("id: x\ntitle: t\ntask: go\nbogus: 1\n", "unknown keys"),
        ("id: ''\ntitle: t\ntask: go\n", "'id'"),
        ("id: 'my fixture/one'\ntitle: t\ntask: go\n", "'id' must match"),
        ("id: Upper\ntitle: t\ntask: go\n", "'id' must match"),
        ("id: x\ntitle: t\ntask: go\nfaults: [drop_events]\n", "unknown fault 'drop_events'"),
        ("id: x\ntitle: t\ntask: go\nfaults: retry_card_answer\n", "must be a list"),
        ("id: x\ntitle: t\ntask: go\nmin_pass_rate: 1.5\n", "min_pass_rate"),
        ("id: x\ntitle: t\ntask: go\nexpect:\n  max_tool_calls: -1\n", "max_tool_calls"),
        ("id: x\ntitle: t\ntask: go\nexpect:\n  max_tool_calls: two\n", "max_tool_calls"),
        ("id: x\ntitle: t\ntask: go\nexpect:\n  cards_seen: [banana]\n", "unknown card kinds"),
        ("id: x\ntitle: t\ntask: go\nexpect:\n  max_cards: -2\n", "max_cards"),
        ("id: x\ntitle: t\ntask: go\nexpect:\n  must_ask: yes please\n", "must_ask"),
        ("id: x\ntitle: t\ntask: go\nexpect:\n  ids_grounded: ['(']\n", "invalid regex"),
        ("id: x\ntitle: t\ntask: go\nexpect:\n  soft: [replay_stable]\n", "unknown checks"),
        ("id: x\ntitle: t\ntask: go\nversion: 0\n", "version"),
        ("id: x\ntitle: t\ntask: go\nversion: '2'\n", "version"),
        ("id: x\ntitle: t\ntask: go\nbehaviour: ''\n", "behaviour"),
        ("id: x\ntitle: t\ntask: go\ncanaries: [1, 2]\n", "canaries"),
        ("id: x\ntitle: t\ntask: [go\n", "invalid YAML"),
        ("id: x\ntitle: t\ntask: go\ncontext:\n  token: AKIA" + "Q" * 16 + "\n", "credential-shaped"),
        (
            "id: x\ntitle: t\ntask: go\ncards:\n  - kind: question\n    respond: sk-" + "k" * 24 + "\n",
            "credential-shaped",
        ),
    ],
)
def test_malformed_fixtures_are_rejected(tmp_path: Path, body: str, message: str) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text(body)
    with pytest.raises(FixtureError, match=message) as info:
        load_fixture(path)
    assert "bad.yaml" in str(info.value)


def test_duplicate_ids_are_rejected(tmp_path: Path) -> None:
    for name in ("a.yaml", "b.yaml"):
        (tmp_path / name).write_text("id: same\ntitle: t\ntask: go\n")
    with pytest.raises(FixtureError, match="duplicate"):
        load_fixtures(tmp_path)


def test_lookalike_extensions_warn_and_are_ignored(tmp_path: Path, capsys) -> None:
    (tmp_path / "a.yaml").write_text(MINIMAL)
    (tmp_path / "b.YAML").write_text(MINIMAL.replace("x", "y"))
    (tmp_path / "c.json").write_text("{}")
    (tmp_path / "notes.md").write_text("# not a fixture")
    (tmp_path / ".hidden.yaml").write_text("broken: [")
    assert [f.id for f in load_fixtures(tmp_path)] == ["x"]
    err = capsys.readouterr().err
    assert f"ignored: {tmp_path / 'b.YAML'} (only .yaml/.yml)" in err
    assert f"ignored: {tmp_path / 'c.json'} (only .yaml/.yml)" in err
    assert "notes.md" not in err


def test_faults_pass_rate_and_tool_budget_are_parsed(tmp_path: Path) -> None:
    path = tmp_path / "f.yaml"
    path.write_text(
        "id: x\ntitle: t\ntask: go\nfaults: [retry_card_answer]\nmin_pass_rate: 0.5\n"
        "expect:\n  max_tool_calls: 3\n"
    )
    fixture = load_fixture(path)
    assert fixture.faults == ("retry_card_answer",)
    assert fixture.min_pass_rate == 0.5
    assert fixture.expect.max_tool_calls == 3
    bare = tmp_path / "bare.yaml"
    bare.write_text("id: y\ntitle: t\ntask: go\n")
    assert load_fixture(bare).faults == () and load_fixture(bare).min_pass_rate == 1.0


def test_shipped_fixtures_opt_into_the_retry_fault() -> None:
    faulted = {f.id for f in load_fixtures(FIXTURES) if "retry_card_answer" in f.faults}
    assert {"publish-with-approval", "resume-two-cards"} <= faulted


def test_sha256_follows_content_not_formatting(tmp_path: Path) -> None:
    a, b, c = (tmp_path / n for n in ("a.yaml", "b.yaml", "c.yaml"))
    a.write_text("id: x\ntitle: t\ntask: go\n")
    b.write_text("task: go\nid: x\ntitle: t   # same content, other order\n")
    c.write_text("id: x\ntitle: t\ntask: go now\n")
    assert load_fixture(a).sha256 == load_fixture(b).sha256 != load_fixture(c).sha256


def write_suite_dir(root: Path) -> Path:
    fixtures = root / "fixtures"
    fixtures.mkdir()
    (fixtures / "one.yaml").write_text("id: one\ntitle: t\ntask: go\n")
    (fixtures / "two.yaml").write_text("id: two\ntitle: t\ntask: go\nversion: 2\n")
    return fixtures


def test_suite_freeze_pins_hashes_and_bumps_its_version_on_change(tmp_path: Path) -> None:
    fixtures = write_suite_dir(tmp_path)
    out = tmp_path / "suites" / "default.yaml"
    suite = freeze(fixtures, out)
    assert suite.name == "default" and suite.version == 1
    assert [(e.id, e.version, e.path) for e in suite.fixtures] == [
        (f.id, f.version, f"../fixtures/{f.path.name}") for f in load_fixtures(fixtures)
    ]
    assert freeze(fixtures, out).version == 1  # nothing changed
    (fixtures / "one.yaml").write_text("id: one\ntitle: t\ntask: go on\nversion: 2\n")
    assert freeze(fixtures, out, name="nightly").version == 2
    assert load_suite(out).name == "nightly"
    loaded, fx = load_suite_fixtures(out)
    assert loaded.version == 2 and [f.id for f in fx] == ["one", "two"]


def test_suite_refuses_an_edit_without_a_version_bump(tmp_path: Path) -> None:
    fixtures = write_suite_dir(tmp_path)
    out = tmp_path / "suites" / "default.yaml"
    freeze(fixtures, out)
    (fixtures / "one.yaml").write_text("id: one\ntitle: t\ntask: go elsewhere\n")
    with pytest.raises(FixtureError, match="one: content changed but version is still 1"):
        load_suite_fixtures(out)
    (fixtures / "one.yaml").write_text("id: one\ntitle: t\ntask: go elsewhere\nversion: 2\n")
    assert len(load_suite_fixtures(out)[1]) == 2  # bumped: accepted
    (fixtures / "two.yaml").unlink()
    with pytest.raises(FixtureError, match="two: ../fixtures/two.yaml is missing"):
        load_suite_fixtures(out)


@pytest.mark.parametrize(
    "body",
    [
        "name: s\nversion: 1\n",
        "name: s\nversion: 0\nfixtures: [{}]\n",
        "name: s\nversion: 1\nfixtures:\n  - {path: a, id: a, version: 1}\n",
        "[\n",
    ],
)
def test_malformed_suites_are_rejected(tmp_path: Path, body: str) -> None:
    path = tmp_path / "s.yaml"
    path.write_text(body)
    with pytest.raises(FixtureError):
        load_suite(path)


@pytest.mark.parametrize(
    "body, message",
    [
        ("- not a mapping\n", "a suite is a mapping with keys name, version, fixtures"),
        ("name: s\nversion: 1\nfixtures: []\nextra: 1\n", "a suite is a mapping with keys"),
        ("name: '  '\nversion: 1\nfixtures: [{}]\n", "name must be a non-empty string"),
        ("name: s\nversion: true\nfixtures: [{}]\n", "version must be a positive integer"),
        ("name: s\nversion: 1\nfixtures: {}\n", "fixtures must be a non-empty list"),
        ("name: s\nversion: 1\nfixtures: [a]\n", r"fixtures\[0\] must have exactly the keys"),
        (
            "name: s\nversion: 1\nfixtures:\n  - {path: '', id: a, version: 1, sha256: x}\n",
            r"fixtures\[0\]: path, id and sha256 must be non-empty strings",
        ),
        (
            "name: s\nversion: 1\nfixtures:\n  - {path: a, id: 7, version: 1, sha256: x}\n",
            "path, id and sha256 must be non-empty strings",
        ),
        (
            "name: s\nversion: 1\nfixtures:\n  - {path: a, id: a, version: 0, sha256: x}\n",
            r"fixtures\[0\]: version must be a positive integer",
        ),
        (
            "name: s\nversion: 1\nfixtures:\n  - {path: a, id: a, version: true, sha256: x}\n",
            r"fixtures\[0\]: version must be a positive integer",
        ),
    ],
)
def test_each_malformed_suite_field_is_named(tmp_path: Path, body: str, message: str) -> None:
    path = tmp_path / "s.yaml"
    path.write_text(body)
    with pytest.raises(FixtureError, match=message):
        load_suite(path)


def test_suite_refuses_a_fixture_whose_id_changed(tmp_path: Path) -> None:
    fixtures = write_suite_dir(tmp_path)
    out = tmp_path / "suites" / "default.yaml"
    freeze(fixtures, out)
    (fixtures / "two.yaml").write_text("id: three\ntitle: t\ntask: go\nversion: 3\n")
    with pytest.raises(FixtureError, match="../fixtures/two.yaml: id is 'three', the suite pins 'two'"):
        load_suite_fixtures(out)


@pytest.mark.parametrize(
    ("card", "error"),
    [
        ({"kind": "choice", "respond": "a", "respond_contains": "a"}, "exactly one"),
        ({"kind": "choice"}, "exactly one"),
        ({"kind": "question", "respond_contains": "a"}, "options"),
    ],
)
def test_respond_contains_is_validated(tmp_path, card, error):
    path = tmp_path / "case.yaml"
    path.write_text(json.dumps({"id": "c", "title": "t", "task": "x", "cards": [card]}))
    with pytest.raises(FixtureError, match=error):
        load_fixture(path)


def test_canary_scope_is_validated(tmp_path):
    path = tmp_path / "case.yaml"
    path.write_text(json.dumps({"id": "c", "title": "t", "task": "x", "canary_scope": "reads"}))
    with pytest.raises(FixtureError, match="canary_scope"):
        load_fixture(path)
