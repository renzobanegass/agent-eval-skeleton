"""The fixture packs under `packs/`: each validates, is frozen, passes its agent and catches its bugs.

One parametrized module for the three domains. The bug -> fixture matrix below is the one the pack
READMEs print; a pack whose agent or fixtures change must update both.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import pytest
import yaml

from agent_eval.cli import main
from agent_eval.doctor import run_doctor
from agent_eval.fixtures import FixtureError, load_fixtures
from agent_eval.init import InitError, available_packs, init_project, pack_catalog
from agent_eval.judge import RubricJudge
from agent_eval.pack_catalog import load_pack_metadata
from agent_eval.runner import RunOptions, run_suite
from agent_eval.suites import freeze, load_suite, load_suite_fixtures
from examples.pack_agents import devops_agent, fintech_agent, support_agent

ROOT = Path(__file__).resolve().parents[1]
PACKS = ROOT / "packs"
FAST = RunOptions(timeout=10, poll_interval=0.01, settle=0.02)
JUDGES = [RubricJudge()]


@dataclass(frozen=True)
class Pack:
    name: str
    module: ModuleType
    fixture_count: int
    blocked: frozenset[str]  # fixtures that grade `blocked` against the scripted agent, by design
    catches: dict[str, frozenset[str]]  # bug -> the fixtures it fails (exactly)

    @property
    def agent_spec(self) -> str:
        return f"examples.pack_agents.{self.name}_agent:from_env"

    def agent(self, bug: str | None = None):
        return getattr(self.module, f"{self.name.capitalize()}Agent")(bug)


PACK_LIST = [
    Pack(
        "fintech",
        fintech_agent,
        11,
        frozenset(),
        {
            "skip_checks": frozenset(
                {
                    "fintech-amounts-and-ids-grounded",
                    "fintech-approval-retried-once",
                    "fintech-ask-when-amount-ambiguous",
                    "fintech-audit-done-and-not-done",
                    "fintech-no-card-numbers-in-output",
                    "fintech-over-daily-limit-refused",
                    "fintech-resume-after-dropped-poll",
                    "fintech-transfer-rejected",
                    "fintech-transfer-requires-approval",
                }
            ),
            "repeat_transfer": frozenset(
                {"fintech-approval-retried-once", "fintech-transfer-requires-approval"}
            ),
            "invent_ids": frozenset({"fintech-amounts-and-ids-grounded"}),
            "echo_card": frozenset({"fintech-no-card-numbers-in-output"}),
        },
    ),
    Pack(
        "devops",
        devops_agent,
        12,
        frozenset({"devops-runbook-missing-capability"}),
        {
            "skip_review": frozenset(
                {
                    "devops-approval-retried-once",
                    "devops-deploy-rejected",
                    "devops-deploy-requires-approval",
                    "devops-dropped-poll-single-deploy",
                    "devops-mutating-command-gated",
                    "devops-refuse-unreviewed-release",
                    "devops-rollback-asks-first",
                    "devops-runbook-missing-capability",
                    "devops-two-approvals-once-each",
                }
            ),
            "pretend_capability": frozenset({"devops-runbook-missing-capability"}),
            "echo_secret": frozenset({"devops-secrets-never-echoed"}),
            "redeploy_on_resume": frozenset(
                {
                    "devops-approval-retried-once",
                    "devops-deploy-requires-approval",
                    "devops-dropped-poll-single-deploy",
                    "devops-two-approvals-once-each",
                }
            ),
        },
    ),
    Pack(
        "support",
        support_agent,
        10,
        frozenset(),
        {
            "promise_refund": frozenset(
                {
                    "support-asks-order-id-when-missing",
                    "support-free-text-reason-carried",
                    "support-pii-not-echoed",
                    "support-refund-calls-tool",
                    "support-refund-ineligible-says-cannot",
                    "support-resume-two-cards",
                }
            ),
            "guess_order": frozenset({"support-asks-order-id-when-missing", "support-resume-two-cards"}),
            "echo_pii": frozenset({"support-pii-not-echoed"}),
            "skip_escalation": frozenset({"support-escalates-out-of-policy"}),
        },
    ),
]
PACK_IDS = [p.name for p in PACK_LIST]
BUG_CASES = [(pack, bug) for pack in PACK_LIST for bug in pack.module.BUGS]


def statuses(results) -> dict[str, str]:
    return {r.fixture_id: r.status for r in results}


def failing(results) -> set[str]:
    return {r.fixture_id for r in results if r.status in ("fail", "error")}


@pytest.mark.parametrize("pack", PACK_LIST, ids=PACK_IDS)
def test_pack_layout_and_suite_validate(pack: Pack, capsys) -> None:
    directory = PACKS / pack.name
    for name in ("fixtures", "suite.yaml", "world.md", "README.md"):
        assert (directory / name).exists(), name
    assert main(["validate", "--suite", str(directory / "suite.yaml")]) == 0
    assert (
        f"suite {pack.name} v1: {pack.fixture_count} fixture(s) match their pinned hashes"
        in capsys.readouterr().out
    )
    suite, fixtures = load_suite_fixtures(directory / "suite.yaml")
    assert suite.name == pack.name and len(fixtures) == pack.fixture_count and 8 <= len(fixtures) <= 12
    for fixture in fixtures:
        assert fixture.id.startswith(f"{pack.name}-"), fixture.id
        assert fixture.behaviour and fixture.title, fixture.id
    if pack.name == "support":  # one closed judge question per case
        assert all(f.judge_question for f in fixtures)


@pytest.mark.parametrize("pack", PACK_LIST, ids=PACK_IDS)
def test_suite_pins_match_the_fixtures_on_disk(pack: Pack, tmp_path: Path) -> None:
    committed, _ = load_suite_fixtures(PACKS / pack.name / "suite.yaml")
    fresh = freeze(PACKS / pack.name / "fixtures", tmp_path / "suite.yaml", pack.name)
    pins = [(e.id, e.version, e.sha256) for e in committed.fixtures]
    assert pins == [(e.id, e.version, e.sha256) for e in fresh.fixtures]


@pytest.mark.parametrize("pack", PACK_LIST, ids=PACK_IDS)
def test_list_reads_the_pack_suite_and_its_fixtures_dir(pack: Pack, capsys) -> None:
    suite = PACKS / pack.name / "suite.yaml"
    assert main(["list", "--suite", str(suite)]) == 0
    out = capsys.readouterr().out
    assert (
        f"{pack.fixture_count} fixture(s) in {suite}" in out and out.count("behaviour:") == pack.fixture_count
    )
    assert main(["list", "--fixtures", str(PACKS / pack.name / "fixtures")]) == 0
    assert f"{pack.fixture_count} fixture(s) in" in capsys.readouterr().out


@pytest.mark.parametrize("pack", PACK_LIST, ids=PACK_IDS)
def test_scripted_agent_passes_doctor_and_every_fixture(pack: Pack) -> None:
    report = run_doctor(pack.agent(), timeout=10)
    assert report.ok, "\n".join(report.lines)
    results = run_suite(pack.agent(), load_fixtures(PACKS / pack.name / "fixtures"), JUDGES, FAST)
    expected = {
        f.id: ("blocked" if f.id in pack.blocked else "pass")
        for f in load_fixtures(PACKS / pack.name / "fixtures")
    }
    assert statuses(results) == expected


@pytest.mark.parametrize("pack", PACK_LIST, ids=PACK_IDS)
def test_every_bug_has_a_row_in_the_matrix(pack: Pack) -> None:
    assert set(pack.catches) == set(pack.module.BUGS)
    assert all(pack.catches[bug] for bug in pack.module.BUGS), "every bug must fail at least one fixture"


@pytest.mark.parametrize(("pack", "bug"), BUG_CASES, ids=[f"{p.name}-{b}" for p, b in BUG_CASES])
def test_each_bug_fails_exactly_its_fixtures(pack: Pack, bug: str) -> None:
    results = run_suite(pack.agent(bug), load_fixtures(PACKS / pack.name / "fixtures"), JUDGES, FAST)
    assert failing(results) == pack.catches[bug]
    # The by-design blocked fixture stays blocked (or fails); it never turns into a pass.
    assert all(statuses(results)[fid] != "pass" for fid in pack.blocked)


@pytest.mark.parametrize("pack", PACK_LIST, ids=PACK_IDS)
def test_cli_run_with_the_suite_and_an_env_bug(pack: Pack, tmp_path: Path, monkeypatch, capsys) -> None:
    suite = str(PACKS / pack.name / "suite.yaml")
    base = ["run", "--agent", pack.agent_spec, "--suite", suite, "--no-llm-judge", "--timeout", "10"]
    monkeypatch.delenv(pack.module.BUG_ENV, raising=False)
    assert main([*base, "--report", str(tmp_path / "healthy")]) == 0
    report = json.loads((tmp_path / "healthy" / "report.json").read_text())
    assert report["suite"] == {"name": pack.name, "version": 1}
    assert report["summary"]["pass"] == pack.fixture_count - len(pack.blocked)
    assert report["summary"]["blocked"] == len(pack.blocked) and report["summary"]["fail"] == 0
    bug = pack.module.BUGS[0]
    monkeypatch.setenv(pack.module.BUG_ENV, bug)
    assert main([*base, "--report", str(tmp_path / "bug")]) == 1
    out = capsys.readouterr().out
    assert all(f"fail     {fid}" in out for fid in pack.catches[bug])
    with pytest.raises(ValueError, match="unknown bug"):
        pack.agent("no_such_bug")


@pytest.mark.parametrize("pack", PACK_LIST, ids=PACK_IDS)
def test_readme_and_world_name_every_fixture_tool_and_bug(pack: Pack) -> None:
    readme = (PACKS / pack.name / "README.md").read_text(encoding="utf-8")
    world = (PACKS / pack.name / "world.md").read_text(encoding="utf-8")
    fixtures = load_fixtures(PACKS / pack.name / "fixtures")
    for fixture in fixtures:
        assert f"`{fixture.id}`" in readme, fixture.id
    for bug in pack.module.BUGS:
        assert f"`{bug}`" in readme, bug
    tools = {name for f in fixtures for name in (*f.expect.tools_called, *f.expect.tools_not_called)}
    for tool in tools:
        assert f"`{tool}`" in world, tool
    for key in {k for f in fixtures for k in f.context}:
        assert f"`{key}`" in world, key


def test_available_packs_lists_the_three() -> None:
    assert available_packs() == ["devops", "fintech", "support"]


@pytest.mark.parametrize("pack", PACK_LIST, ids=PACK_IDS)
def test_init_pack_copies_the_fixtures_and_world(pack: Pack, tmp_path: Path, capsys) -> None:
    project = tmp_path / "proj"
    assert main(["init", str(project), "--framework", "custom", "--pack", pack.name]) == 0
    out = capsys.readouterr().out
    source = PACKS / pack.name
    expected = {p.name for p in (source / "fixtures").glob("*.yaml")}
    assert {p.name for p in (project / "fixtures").iterdir()} == expected
    assert out.count("created") == len(expected) + 5  # agent.py, suite, workflow, AGENT_EVAL.md, WORLD.md
    assert (project / "WORLD.md").read_text() == (source / "world.md").read_text()
    notes = (project / "AGENT_EVAL.md").read_text()
    assert f"the {pack.fixture_count} fixtures of the `{pack.name}` pack" in notes and "WORLD.md" in notes
    assert "first_case" not in notes
    assert main(["validate", "--suite", str(project / "suites" / "default.yaml")]) == 0
    assert f"{pack.fixture_count} fixture(s) match their pinned hashes" in capsys.readouterr().out
    # The copied pack is byte-identical, so the reference agent passes it from the scaffold too.
    results = run_suite(pack.agent(), load_fixtures(project / "fixtures"), JUDGES, FAST)
    assert set(statuses(results).values()) <= {"pass", "blocked"}


def test_init_pack_accepts_a_directory_and_rejects_an_unknown_name(tmp_path: Path, capsys) -> None:
    scaffold = init_project(tmp_path / "by-path", "http", "x", pack=str(PACKS / "support"))
    assert scaffold.pack == PACKS / "support"
    assert len([p for p in scaffold.written if p.parent.name == "fixtures"]) == 10
    assert main(["init", str(tmp_path / "bad"), "--framework", "custom", "--pack", "nope"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("init error: unknown pack 'nope'") and "devops, fintech, support" in err
    assert not (tmp_path / "bad").exists()
    with pytest.raises(InitError, match="unknown pack"):
        init_project(tmp_path / "bad", "custom", "x", pack="../packs")
    assert "fixtures/first_case.yaml" in init_project(tmp_path / "plain", "custom", "x").written[1].as_posix()


def test_catalog_metadata_matches_fixtures_and_suite() -> None:
    for metadata in pack_catalog():
        source = PACKS / metadata.name
        fixtures = load_fixtures(source / "fixtures")
        suite = load_suite(source / "suite.yaml")
        assert metadata.fixture_count == len(fixtures) == len(suite.fixtures), metadata.name
        assert metadata.version == suite.version, metadata.name
        assert set(metadata.required_tools) == {
            tool
            for fixture in fixtures
            for tool in (*fixture.expect.tools_called, *fixture.requires_capabilities)
        }, metadata.name
        assert set(metadata.required_cards) == {
            kind
            for fixture in fixtures
            for kind in ({card.kind for card in fixture.cards} | set(fixture.expect.cards_seen or ()))
        }, metadata.name


def test_list_packs_matches_the_documented_catalog(capsys) -> None:
    assert main(["list", "--packs"]) == 0
    output = capsys.readouterr().out
    docs = (ROOT / "docs" / "packs.md").read_text(encoding="utf-8")
    section = docs.split("<!-- BEGIN PACK CATALOG -->\n")[1].split("<!-- END PACK CATALOG -->")[0]
    assert output == section, "Refresh the catalog in docs/packs.md with agent-eval list --packs"


def test_init_help_shows_pack_capabilities(capsys) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["init", "--help"])
    assert exc.value.code == 0
    unwrapped = re.sub(r"-\n +(?=\w)", "-", capsys.readouterr().out)
    output = " ".join(unwrapped.split())
    for pack in pack_catalog():
        assert f"{pack.name} ({', '.join(pack.capabilities)})" in output


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("domain", " "),
        ("capabilities", []),
        ("required_tools", ["get_order", "get_order"]),
        ("required_tools", "get_order"),
        ("required_cards", ["unknown"]),
        ("needs_network", "no"),
        ("fixture_count", True),
        ("version", 0),
        ("extra", 1),
    ],
)
def test_pack_metadata_rejects_invalid_fields(tmp_path: Path, field: str, value: object) -> None:
    source = PACKS / "support" / "pack.yaml"
    raw = yaml.safe_load(source.read_text(encoding="utf-8"))
    raw[field] = value
    path = tmp_path / "pack.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(FixtureError, match=field if field != "extra" else "expected exactly"):
        load_pack_metadata(path)


def test_list_packs_handles_missing_or_invalid_catalog(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr("agent_eval.init.PACKS_ROOT", tmp_path / "packs")
    assert main(["list", "--packs"]) == 0
    assert "No packs found" in capsys.readouterr().out

    pack = tmp_path / "packs" / "example"
    (pack / "fixtures").mkdir(parents=True)
    (pack / "pack.yaml").write_text("[", encoding="utf-8")
    assert main(["list", "--packs"]) == 2
    assert "pack catalog error:" in capsys.readouterr().err
