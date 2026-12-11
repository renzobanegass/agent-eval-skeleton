"""`agent-eval init` writes a project that works before anything is edited.

Every framework scaffolds, nothing is overwritten without `--force`, the frozen
suite validates, the `custom` skeleton passes `doctor` and its first fixture
through the real CLI in a subprocess, and each framework template imports when
its framework is installed (skipped otherwise).
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

from agent_eval import __version__
from agent_eval.cli import main
from agent_eval.init import (
    ACTION_REPO,
    AGENT_TEMPLATES,
    FRAMEWORKS,
    InitError,
    init_project,
    render,
    slug,
    template,
    template_names,
)
from agent_eval.suites import load_suite_fixtures

ROOT = Path(__file__).resolve().parents[1]
COMMON = (
    "fixtures/first_case.yaml",
    "suites/default.yaml",
    ".github/workflows/agent-eval.yml",
    "AGENT_EVAL.md",
)
IMPORT_MODULE = {"pydantic-ai": "pydantic_ai", "langgraph": "langgraph", "openai-agents": "agents"}
TOKEN = re.compile(r"__[A-Z_]+__")


def agent_eval(*argv: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "agent_eval", *argv], cwd=cwd, capture_output=True, text=True, timeout=120
    )


def python(code: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-c", code], cwd=cwd, capture_output=True, text=True, timeout=120)


@pytest.mark.parametrize("framework", FRAMEWORKS)
def test_every_framework_scaffolds_a_validating_project(tmp_path: Path, capsys, framework: str) -> None:
    project = tmp_path / "proj"  # does not exist yet: init creates it
    assert main(["init", str(project), "--framework", framework, "--name", "My Agent!"]) == 0
    out = capsys.readouterr().out
    expected = [*COMMON] if framework == "http" else ["agent.py", *COMMON]
    assert [line.split()[1] for line in out.splitlines() if line.startswith("created")] == [
        str(project / p) for p in expected
    ]
    target = "--agent-url http://127.0.0.1:8765" if framework == "http" else "--agent agent:agent"
    assert out.rstrip().endswith(f"next: cd {project} && agent-eval doctor {target}")
    for rel in expected:
        text = (project / rel).read_text(encoding="utf-8")
        assert text and not TOKEN.search(text), f"{rel} still has a template placeholder"
    assert main(["validate", "--suite", str(project / "suites" / "default.yaml")]) == 0
    assert "1 fixture(s) match their pinned hashes" in capsys.readouterr().out
    suite, fixtures = load_suite_fixtures(project / "suites" / "default.yaml")
    assert (suite.name, suite.version) == ("default", 1)
    assert [f.id for f in fixtures] == ["first-case"] and fixtures[0].judge_question
    assert fixtures[0].behaviour and fixtures[0].expect.outcome == "final"
    workflow_text = (project / ".github" / "workflows" / "agent-eval.yml").read_text()
    workflow = yaml.safe_load(workflow_text)
    assert workflow["permissions"] == {"contents": "read", "pull-requests": "write"}
    action = workflow["jobs"]["evals"]["steps"][-1]
    assert action["uses"] == f"{ACTION_REPO}@v{__version__}"
    key, value = ("agent-url", "http://127.0.0.1:8765") if framework == "http" else ("agent", "agent:agent")
    assert action["with"] == {
        key: value,
        "suite": "suites/default.yaml",
        "judge": "none",
        "report-dir": "out",
    }
    for step in workflow["jobs"]["evals"]["steps"]:  # every third-party action is pinned to a commit
        if "uses" in step and step is not action:
            assert re.fullmatch(r"actions/[\w-]+@[0-9a-f]{40}", step["uses"]), step["uses"]
    # the manual form stays in a comment, so a team that wants to own the steps can copy it
    assert f"agent-eval run {target} --suite suites/default.yaml --judge none --report out" in workflow_text
    assert f"agent-eval doctor {target}" in workflow_text and "--judge claude-code" in workflow_text
    assert "compare baseline/report.json out/report.json --markdown" in workflow_text
    notes = (project / "AGENT_EVAL.md").read_text()
    assert notes.startswith("# Evals for my-agent") and "agent-eval compare" in notes
    if framework != "http":
        source = (project / "agent.py").read_text()
        compile(source, "agent.py", "exec")  # syntax, without importing the framework
        assert '"name": "my-agent"' in source and "TODO" in source
        assert "InMemoryRun" in source and "InMemoryAgent" in source


def test_custom_scaffold_passes_doctor_validate_and_run_before_any_edit(tmp_path: Path) -> None:
    init = agent_eval("init", "--framework", "custom", cwd=tmp_path)
    assert init.returncode == 0, init.stderr
    assert init.stdout.splitlines()[0] == "created   agent.py"
    assert init.stdout.rstrip().endswith("next: agent-eval doctor --agent agent:agent")
    doctor = agent_eval("doctor", "--agent", "agent:agent", cwd=tmp_path)
    assert doctor.returncode == 0, doctor.stdout + doctor.stderr
    lines = doctor.stdout.splitlines()
    assert len(lines) == 16 and all(line.startswith("ok    ") for line in lines), doctor.stdout
    assert f"identity — name={slug(tmp_path.name)}, version=0.1" in doctor.stdout
    validate = agent_eval("validate", cwd=tmp_path)  # the default fixtures/ directory
    assert validate.returncode == 0 and "ok  first-case  v1  (first_case.yaml)" in validate.stdout
    run = agent_eval(
        "run",
        "--agent",
        "agent:agent",
        "--suite",
        "suites/default.yaml",
        "--judge",
        "none",
        "--report",
        "out",
        cwd=tmp_path,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "pass     first-case" in run.stdout
    report = json.loads((tmp_path / "out" / "report.json").read_text())
    assert report["summary"] == {"total": 1, "pass": 1, "partial": 0, "fail": 0, "blocked": 0, "error": 0}
    assert report["suite"] == {"name": "default", "version": 1}
    transcript = json.loads((tmp_path / "out" / "transcripts" / "first-case.json").read_text())
    kinds = [e["type"] for e in transcript["events"]]
    assert kinds == ["card", "tool_call", "tool_result", "final"]
    assert transcript["state"] == {"tool_calls": 1} and transcript["status"] == "completed"


@pytest.mark.parametrize("framework", sorted(AGENT_TEMPLATES))
def test_generated_adapter_imports_when_its_framework_is_installed(tmp_path: Path, framework: str) -> None:
    if framework in IMPORT_MODULE:
        pytest.importorskip(IMPORT_MODULE[framework])
    init_project(tmp_path, framework, "probe")
    proc = python(
        "import agent; print(agent.agent.identity['name']); print(agent.agent.health()['ok'])", tmp_path
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.split() == ["probe", "True"]
    if importlib.util.find_spec("ruff") is not None:  # the generated file is clean under the default rules
        lint = subprocess.run(
            [
                sys.executable,
                "-m",
                "ruff",
                "check",
                "--isolated",
                "--select",
                "E,F,I",
                "--line-length",
                "110",
                "agent.py",
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
        )
        assert lint.returncode == 0, lint.stdout


def test_cli_adapters_report_a_missing_binary_as_an_error_event_not_a_crash(tmp_path: Path) -> None:
    init_project(tmp_path, "codex", "probe")
    code = (
        "import agent, time\n"
        "agent.BINARY = 'no-such-codex-binary'\n"
        "run = agent.agent.start('doctor: emit one approval card then finish', {})\n"
        "while not run.done: time.sleep(0.01)\n"
        "events, done = run.events(0)\n"
        "print(done, events[0]['type'], events[0]['message'])\n"
    )
    proc = python(code, tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.startswith("True error 'no-such-codex-binary' not found")


def test_refuses_to_overwrite_without_force_and_overwrites_with_it(tmp_path: Path, capsys) -> None:
    assert main(["init", str(tmp_path), "--framework", "custom", "--name", "one"]) == 0
    capsys.readouterr()
    marker = "# edited by hand\n"
    (tmp_path / "agent.py").write_text(marker)
    suite_before = (tmp_path / "suites" / "default.yaml").read_text()
    assert main(["init", str(tmp_path), "--framework", "custom", "--name", "two"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("init error: refusing to overwrite") and "--force" in err
    assert str(tmp_path / "agent.py") in err and str(tmp_path / "suites" / "default.yaml") in err
    assert (tmp_path / "agent.py").read_text() == marker  # nothing was touched
    with pytest.raises(InitError, match="refusing to overwrite"):
        init_project(tmp_path, "custom", "two")
    assert main(["init", str(tmp_path), "--framework", "custom", "--name", "two", "--force"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"overwrote {tmp_path / 'agent.py'}\n") and out.count("overwrote") == 5
    source = (tmp_path / "agent.py").read_text()
    assert marker not in source and '"name": "two"' in source
    assert (tmp_path / "suites" / "default.yaml").read_text() == suite_before  # same fixture, same pins


def test_name_defaults_to_the_directory_name_as_a_slug(tmp_path: Path) -> None:
    project = tmp_path / "Sales Reports (v2)"
    scaffold = init_project(project, "custom")
    assert scaffold.name == "sales-reports-v2"
    assert '"name": "sales-reports-v2"' in (project / "agent.py").read_text()
    assert slug("---") == "my-agent" and slug("My_Agent") == "my-agent"
    assert scaffold.next_command == f"cd {project} && agent-eval doctor --agent agent:agent"
    assert init_project(tmp_path / "here", "http").next_command.endswith("--agent-url http://127.0.0.1:8765")


def test_render_fails_closed_on_a_placeholder_without_a_value() -> None:
    assert render("a __X__ b", {"X": "1"}) == "a 1 b"
    with pytest.raises(InitError, match=r"\['__Y__'\]"):
        render("a __X__ __Y__", {"X": "1"})
    with pytest.raises(InitError, match="unknown framework"):
        init_project(Path("."), "flask")


def test_templates_are_package_data_and_every_referenced_one_exists() -> None:
    names = template_names()
    needed = {
        *AGENT_TEMPLATES.values(),
        "first_case_custom.yaml.tmpl",
        "first_case_model.yaml.tmpl",
        "workflow.yml.tmpl",
        "workflow_http.yml.tmpl",
        "AGENT_EVAL.md.tmpl",
    }
    assert needed <= set(names), sorted(needed - set(names))
    assert all(template(name).strip() for name in names)
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "templates/*.tmpl" in pyproject["tool"]["setuptools"]["package-data"]["agent_eval"]
    assert "graft agent_eval/templates" in (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
    assert {p.name for p in (ROOT / "agent_eval" / "templates").iterdir() if p.is_file()} == set(names)


@pytest.mark.parametrize(
    ("framework", "model_env"),
    [("langgraph", "LANGGRAPH_MODEL"), ("openai-agents", "OPENAI_AGENTS_MODEL")],
)
def test_generated_model_defaults_run_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, framework: str, model_env: str
) -> None:
    pytest.importorskip(IMPORT_MODULE[framework])
    monkeypatch.delenv(model_env, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "unused-test-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:1")
    init_project(tmp_path, framework, "offline")
    doctor = agent_eval("doctor", "--agent", "agent:agent", "--timeout", "5", cwd=tmp_path)
    assert doctor.returncode == 0, doctor.stdout + doctor.stderr
    assert "model=scripted" in doctor.stdout
    assert "ok    card_round_trip" in doctor.stdout
    run = agent_eval(
        "run", "--agent", "agent:agent", "--suite", "suites/default.yaml", "--judge", "none", cwd=tmp_path
    )
    assert run.returncode == 0, run.stdout + run.stderr
    transcript = json.loads((tmp_path / "out/transcripts/first-case.json").read_text())
    assert [event["type"] for event in transcript["events"]] == ["final"]
    assert transcript["events"][0]["text"] == "Hello, team!"
