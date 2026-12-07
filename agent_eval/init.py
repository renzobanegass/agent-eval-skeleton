"""`agent-eval init`: a working adapter, a first fixture, a frozen suite and a workflow in one command.

The templates live in `agent_eval/templates/` and ship with the wheel. They are
rendered by replacing a handful of `__TOKEN__` placeholders (the agent name, the
`--agent` / `--agent-url` target, the install line); the suite manifest is not a
template, it is written by `agent_eval.suites.freeze`, the same code path as
`agent-eval suite freeze`, so the scaffold is frozen the way a real suite is.
Existing files are never overwritten unless `force=True`; the check happens
before anything is written, so a refused run leaves the directory untouched.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from agent_eval.suites import freeze

FRAMEWORKS = ("custom", "http", "pydantic-ai", "langgraph", "openai-agents", "claude-code", "codex")
DEFAULT_URL = "http://127.0.0.1:8765"
PACKAGE = "agent-eval-skeleton"
#: The framework extra installed with the package, when the template needs one.
EXTRAS = {"pydantic-ai": "pydantic", "langgraph": "langgraph", "openai-agents": "openai-agents"}
#: The adapter template per framework; `http` has none, the user's service already speaks the contract.
AGENT_TEMPLATES = {
    "custom": "agent_custom.py.tmpl",
    "pydantic-ai": "agent_pydantic_ai.py.tmpl",
    "langgraph": "agent_langgraph.py.tmpl",
    "openai-agents": "agent_openai_agents.py.tmpl",
    "claude-code": "agent_claude_code.py.tmpl",
    "codex": "agent_codex.py.tmpl",
}
CLI_FRAMEWORKS = ("claude-code", "codex")
FIXTURE = Path("fixtures") / "first_case.yaml"
SUITE = Path("suites") / "default.yaml"
WORKFLOW = Path(".github") / "workflows" / "agent-eval.yml"
NOTES = Path("AGENT_EVAL.md")
AGENT = Path("agent.py")
_TOKEN = re.compile(r"__[A-Z_]+__")
_SLUG = re.compile(r"[^a-z0-9]+")


class InitError(ValueError):
    """The scaffold cannot be written (unknown framework, files in the way)."""


@dataclass(frozen=True)
class Scaffold:
    """What `init_project` wrote: every path (as given, under the directory) and the command to run next."""

    directory: Path
    framework: str
    name: str
    written: tuple[Path, ...]
    overwritten: tuple[Path, ...]
    next_command: str


def template(name: str) -> str:
    """The text of a packaged template."""
    return resources.files("agent_eval").joinpath("templates", name).read_text(encoding="utf-8")


def template_names() -> list[str]:
    """Every packaged template, sorted (what the wheel must carry)."""
    directory = resources.files("agent_eval").joinpath("templates")
    return sorted(entry.name for entry in directory.iterdir() if entry.name.endswith(".tmpl"))


def render(text: str, values: dict[str, str]) -> str:
    """Replace every `__TOKEN__` in `text`; a token without a value is a bug in the template."""
    for token, value in values.items():
        text = text.replace(f"__{token}__", value)
    if left := sorted(set(_TOKEN.findall(text))):
        raise InitError(f"template placeholders without a value: {left}")
    return text


def slug(name: str) -> str:
    """A fixture-id-shaped name (`^[a-z0-9][a-z0-9-]*$`) out of a directory or project name."""
    cleaned = _SLUG.sub("-", name.lower()).strip("-")
    return cleaned or "my-agent"


def target_for(framework: str) -> str:
    """The `--agent` / `--agent-url` flag the generated commands use."""
    return f"--agent-url {DEFAULT_URL}" if framework == "http" else "--agent agent:agent"


def install_line(framework: str) -> str:
    """The pip line that installs the harness and, when there is one, the framework extra."""
    extra = EXTRAS.get(framework)
    return f'pip install "{PACKAGE}[{extra}]"' if extra else f"pip install {PACKAGE}"


def _install_note(framework: str) -> str:
    if framework in CLI_FRAMEWORKS:
        cli = "Claude Code" if framework == "claude-code" else "Codex CLI"
        return (
            f"# TODO: install {cli} on the runner, with its credentials as a secret; "
            "only `validate` passes until then."
        )
    return "# TODO: add your agent's own dependencies to this line."


def _adapter_note(framework: str) -> str:
    if framework == "http":
        return (
            "No adapter file: your service already speaks the four-endpoint contract "
            f"(docs/http-contract.md). Start it on {DEFAULT_URL} before each command, or change the URL "
            "in the commands above and in the workflow."
        )
    if framework == "custom":
        return (
            "`agent.py`: your adapter on the kit (`InMemoryRun` / `InMemoryAgent`). It echoes the task after "
            "an approval card so `doctor` and the first fixture are green now; the `TODO` markers are "
            "where your agent goes."
        )
    return (
        "`agent.py`: your adapter on the kit (`InMemoryRun` / `InMemoryAgent`) for this framework. The "
        "run loop and the event mapping are done; the `TODO` markers (model, instructions, tools) are "
        "where your agent goes."
    )


def plan(framework: str, name: str) -> dict[Path, str]:
    """Every templated file of the scaffold, rendered, keyed by its path relative to the directory."""
    if framework not in FRAMEWORKS:
        raise InitError(f"unknown framework {framework!r}; choose from {', '.join(FRAMEWORKS)}")
    values = {
        "AGENT_NAME": name,
        "FRAMEWORK": framework,
        "TARGET": target_for(framework),
        "INSTALL": install_line(framework),
        "INSTALL_NOTE": _install_note(framework),
        "ADAPTER_NOTE": _adapter_note(framework),
    }
    fixture = "first_case_custom.yaml.tmpl" if framework == "custom" else "first_case_model.yaml.tmpl"
    workflow = "workflow_http.yml.tmpl" if framework == "http" else "workflow.yml.tmpl"
    files = {
        FIXTURE: render(template(fixture), values),
        WORKFLOW: render(template(workflow), values),
        NOTES: render(template("AGENT_EVAL.md.tmpl"), values),
    }
    if framework in AGENT_TEMPLATES:
        files[AGENT] = render(template(AGENT_TEMPLATES[framework]), values)
    return files


def init_project(
    directory: Path, framework: str, name: str | None = None, *, force: bool = False
) -> Scaffold:
    """Write the scaffold into `directory` (created if missing) and freeze the suite; refuse to overwrite."""
    name = slug(name or directory.resolve().name)
    files = plan(framework, name)
    existing = [p for p in [*files, SUITE] if (directory / p).exists()]
    if existing and not force:
        listed = ", ".join(str(directory / p) for p in existing)
        raise InitError(f"refusing to overwrite {listed}; pass --force to replace them")
    order = [p for p in (AGENT, FIXTURE, SUITE, WORKFLOW, NOTES) if p in files or p == SUITE]
    for path in order:
        if path == SUITE:
            continue
        full = directory / path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(files[path], encoding="utf-8")
    freeze(directory / FIXTURE.parent, directory / SUITE)
    prefix = "" if directory == Path(".") else f"cd {directory} && "
    return Scaffold(
        directory=directory,
        framework=framework,
        name=name,
        written=tuple(directory / p for p in order),
        overwritten=tuple(directory / p for p in existing),
        next_command=f"{prefix}agent-eval doctor {target_for(framework)}",
    )
