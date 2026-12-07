"""The package is built the way the docs promise: one version, a typed wheel, a runnable sdist."""

from __future__ import annotations

import re
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path

import pytest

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
    assert "agent_eval/py.typed" in names
    shipped = {p.name for p in (ROOT / "fixtures").glob("*.yaml")}
    assert shipped and {f"fixtures/{n}" for n in shipped} <= names

    templates = {f"agent_eval/templates/{n}" for n in template_names()}
    assert templates and templates <= names, "the sdist must carry the `init` templates"
    with zipfile.ZipFile(wheel) as whl:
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
