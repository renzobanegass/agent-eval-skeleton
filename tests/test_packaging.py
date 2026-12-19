"""The package is built the way the docs promise: one version, a typed wheel, a runnable sdist."""

from __future__ import annotations

import re
import runpy
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path

import pytest
import yaml

import agent_eval
from agent_eval.init import template_names

ROOT = Path(__file__).resolve().parents[1]


def test_version_has_a_single_source() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert "version" in project["dynamic"]
    assert "version" not in project, "pin the version in agent_eval/__init__.py only"
    assert "__version__" in agent_eval.__all__
    major, minor, patch = agent_eval.__version__.split(".")[:3]
    assert major.isdigit() and minor.isdigit() and patch[:1].isdigit()


def test_public_names_are_importable_from_the_package() -> None:
    for name in agent_eval.__all__:
        assert getattr(agent_eval, name) is not None, name
    assert (ROOT / "agent_eval" / "py.typed").exists(), "the wheel must advertise its type hints"


@pytest.mark.slow
def test_sdist_and_wheel_carry_fixtures_tests_and_type_marker(tmp_path: Path) -> None:
    subprocess.run(
        [sys.executable, "-m", "build", "--outdir", str(tmp_path), str(ROOT)],
        check=True,
        capture_output=True,
        timeout=120,
    )
    [sdist] = tmp_path.glob("*.tar.gz")
    [wheel] = tmp_path.glob("*.whl")
    assert agent_eval.__version__ in sdist.name and agent_eval.__version__ in wheel.name

    with tarfile.open(sdist) as tar:
        names = {"/".join(Path(n).parts[1:]) for n in tar.getnames()}  # strip the top-level dir
        pkg_info = tar.extractfile(next(n for n in tar.getnames() if n.endswith("/PKG-INFO")))
        assert pkg_info is not None
        header = pkg_info.read().decode("utf-8")
    assert f"Version: {agent_eval.__version__}" in header
    assert "tests/conftest.py" in names
    assert {"action.yml", "docs/github-action.md"} <= names
    assert "agent_eval/py.typed" in names
    shipped = {p.name for p in (ROOT / "fixtures").glob("*.yaml")}
    assert shipped and {f"fixtures/{n}" for n in shipped} <= names

    templates = {f"agent_eval/templates/{n}" for n in template_names()}
    assert templates and templates <= names, "the sdist must carry the `init` templates"
    demo_files = {
        "agent_eval/demo_agent.py",
        "agent_eval/demo_fixtures/refuse_unavailable_data.yaml",
        "agent_eval/demo_fixtures/summary_happy_path.yaml",
    }
    assert demo_files <= names
    with zipfile.ZipFile(wheel) as whl:
        for guide in ("AGENTS.md", "skills/agent-eval/SKILL.md"):
            assert whl.read(f"agent_eval/{guide}") == (ROOT / guide).read_bytes()
        assert demo_files <= set(whl.namelist())
        coding = ROOT / "agent_eval" / "coding_agents"
        assets = [*coding.glob("fixtures/*/*.yaml"), coding / "codex-sample.jsonl"]
        assert len(assets) == 25
        for name in ("__init__", "claude_code", "codex", "codex_otel"):
            assert f"agent_eval/coding_agents/{name}.py" in whl.namelist()
        for path in assets:
            assert whl.read(path.relative_to(ROOT).as_posix()) == path.read_bytes()
        assert "agent_eval/py.typed" in whl.namelist()
        assert templates <= set(whl.namelist()), "the wheel must carry the `init` templates"


def test_readme_line_count_claim_is_roughly_true() -> None:
    """The README states the size of agent_eval/; keep the number within 20% of reality."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    match = re.search(r"about ([\d,]+) lines of typed\s+Python", readme)
    assert match, "README should say 'about N lines of typed Python'"
    claimed = int(match.group(1).replace(",", ""))
    actual = sum(len(p.read_text(encoding="utf-8").splitlines()) for p in (ROOT / "agent_eval").rglob("*.py"))
    assert abs(claimed - actual) <= 0.2 * actual, (
        f"README says about {claimed} lines but agent_eval/ has {actual}; update the sentence"
    )


def test_python_m_agent_eval_is_the_command(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    """`python -m agent_eval` runs `agent_eval.cli.main` and exits with its code (2 for a usage error)."""
    monkeypatch.setattr(sys, "argv", ["agent-eval"])
    with pytest.raises(SystemExit) as raised:
        runpy.run_module("agent_eval", run_name="__main__", alter_sys=True)
    assert raised.value.code == 2
    assert "usage: agent-eval" in capsys.readouterr().err


def test_coverage_claims_in_readme_and_docs_track_the_enforced_floor() -> None:
    """README and docs/coverage.md state measured coverage; pyproject's fail_under is two points below it."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    recorded = (ROOT / "docs" / "coverage.md").read_text(encoding="utf-8")
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    floor = pyproject["tool"]["coverage"]["report"]["fail_under"]
    assert pyproject["tool"]["coverage"]["run"] == {"source": ["agent_eval"], "branch": True}

    claim = re.search(r"Measured test coverage: ([\d.]+)% of statements and branches", readme)
    assert claim and "docs/coverage.md" in readme, "README should state the measured coverage with a link"
    python_total = re.search(r"\*\*Python total:\*\* ([\d.]+)%", recorded)
    assert python_total, "docs/coverage.md should record '**Python total:** N%'"
    for number in (float(claim.group(1)), float(python_total.group(1))):
        assert abs(number - (floor + 2)) <= 3, (
            f"{number}% is stale: fail_under is {floor} (measured total minus two); re-measure and update"
        )

    ts_claim = re.search(r"TypeScript kit: ([\d.]+)% of statements", readme)
    ts_total = re.search(r"\*\*TypeScript kit total:\*\* ([\d.]+)%", recorded)
    config = (ROOT / "adapters" / "typescript" / "vitest.config.ts").read_text(encoding="utf-8")
    ts_floor = re.search(r"statements: (\d+)", config)
    assert ts_claim and ts_total and ts_floor, "the TypeScript kit coverage must be stated in all three"
    for number in (float(ts_claim.group(1)), float(ts_total.group(1))):
        assert abs(number - (int(ts_floor.group(1)) + 2)) <= 3, f"{number}% is stale vs vitest.config.ts"


def test_action_input_docs_match_metadata_and_mark_unreleased_inputs() -> None:
    action_inputs = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))["inputs"]
    docs = (ROOT / "docs" / "github-action.md").read_text(encoding="utf-8")
    table = docs.split("## Inputs\n", 1)[1].split("\n## ", 1)[0]
    rows = re.findall(r"^\| `([\w-]+)` \|(.+)$", table, re.MULTILINE)
    assert len(rows) == len(action_inputs)
    assert {name for name, _ in rows} == set(action_inputs)
    from agent_eval import __version__

    # The docs pin the action to the current release, so no input may still be marked unreleased.
    assert f"agent-eval-skeleton@v{__version__}" in docs
    assert "since next release" not in docs
