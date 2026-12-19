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
import shlex
import sys
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from agent_eval import __version__
from agent_eval.fixtures import FixtureError, fixture_paths
from agent_eval.pack_catalog import PackMetadata, load_pack_metadata
from agent_eval.suites import freeze

FRAMEWORKS = ("custom", "http", "pydantic-ai", "langgraph", "openai-agents", "claude-code", "codex")
#: Fixture packs (`packs/<domain>/fixtures/*.yaml` plus `world.md`) live in the repository next to the
#: package, not in the wheel: `--pack <domain>` works from a source checkout or an editable install.
PACKS_ROOT = Path(__file__).resolve().parents[1] / "packs"
PACK_WORLD = "world.md"
DEFAULT_URL = "http://127.0.0.1:8765"
PACKAGE = "agent-eval-skeleton"
ACTION_REPO = "renzobanegass/agent-eval-skeleton"  # the composite action at the repository root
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
FIXTURES_DIR = Path("fixtures")
FIXTURE = FIXTURES_DIR / "first_case.yaml"
SUITE = Path("suites") / "default.yaml"
WORKFLOW = Path(".github") / "workflows" / "agent-eval.yml"
NOTES = Path("AGENT_EVAL.md")
AGENT = Path("agent.py")
WORLD = Path("WORLD.md")  # the pack's world.md, when `--pack` is given
_TOKEN = re.compile(r"__[A-Z_]+__")
_SLUG = re.compile(r"[^a-z0-9]+")
_PACK_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")  # a name under packs/, never a path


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
    pack: Path | None = None  # the pack directory the fixtures were copied from, if any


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


def target_input_for(framework: str) -> str:
    """The same target as a `with:` line of the GitHub Action (`agent-url: URL` or `agent: agent:agent`)."""
    return f"agent-url: {DEFAULT_URL}" if framework == "http" else "agent: agent:agent"


def action_ref() -> str:
    """`owner/repo@vX.Y.Z`: the action pinned to the tag of this very version."""
    return f"{ACTION_REPO}@v{__version__}"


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


def available_packs() -> list[str]:
    """The pack names under the repository's `packs/` (empty when installed from a wheel)."""
    if not PACKS_ROOT.is_dir():
        return []
    return sorted(p.name for p in PACKS_ROOT.iterdir() if (p / "fixtures").is_dir())


def pack_catalog() -> list[PackMetadata]:
    """Load metadata for every discoverable repository pack."""
    return [load_pack_metadata(PACKS_ROOT / name / "pack.yaml") for name in available_packs()]


def pack_choices() -> str:
    """Summarize available packs and their capabilities for init help."""
    try:
        packs = pack_catalog()
    except (FixtureError, OSError):
        return ", ".join(available_packs())
    return "; ".join(f"{pack.name} ({', '.join(pack.capabilities)})" for pack in packs)


def pack_dir(pack: str) -> Path:
    """Resolve `--pack`: a directory holding `fixtures/*.yaml`, or a name under `packs/`."""
    candidate = Path(pack)
    if (candidate / "fixtures").is_dir():
        return candidate
    if _PACK_NAME.fullmatch(pack) and (PACKS_ROOT / pack / "fixtures").is_dir():
        return PACKS_ROOT / pack
    known = ", ".join(available_packs())
    hint = (
        f"one of {known}"
        if known
        else "none is available here (packs ship with the repository, not the wheel)"
    )
    raise InitError(
        f"unknown pack {pack!r}: pass a directory holding fixtures/*.yaml, or a name under packs/ ({hint}); "
        "see agent-eval init --help for capabilities and docs/packs.md for manual copying"
    )


def _fixtures_note(pack: Path | None, count: int) -> str:
    if pack is None:
        return (
            "`fixtures/first_case.yaml`: one behaviour, with every key explained. Add one file per behaviour."
        )
    return (
        f"`fixtures/`: the {count} fixtures of the `{pack.name}` pack, one behaviour each; `WORLD.md` "
        "describes the tools and context they assume. They fail against the scaffold adapter until your "
        "agent speaks that world (packs/<domain>/README.md in the repository has the reference agent)."
    )


def _next_note(pack: Path | None) -> str:
    if pack is None:
        return (
            "Read `fixtures/first_case.yaml`, then write the second fixture for the behaviour you most fear\n"
            "  losing (a refusal case is a good one)."
        )
    return (
        "Read `WORLD.md` and map its tools onto your agent's, then run the suite: every fixture names\n"
        "  the behaviour it measures. Delete the ones that do not apply and re-freeze."
    )


def plan(framework: str, name: str, pack: Path | None = None) -> dict[Path, str]:
    """Every file of the scaffold, rendered, keyed by its path relative to the directory.

    With `pack`, the pack's fixtures (and its `world.md` as `WORLD.md`) replace the single first fixture.
    """
    if framework not in FRAMEWORKS:
        raise InitError(f"unknown framework {framework!r}; choose from {', '.join(FRAMEWORKS)}")
    pack_fixtures = fixture_paths(pack / "fixtures") if pack is not None else []
    if pack is not None and not pack_fixtures:
        raise InitError(f"pack {pack} has no fixtures/*.yaml")
    values = {
        "AGENT_NAME": name,
        "FRAMEWORK": framework,
        "TARGET": target_for(framework),
        "TARGET_INPUT": target_input_for(framework),
        "ACTION_REF": action_ref(),
        "INSTALL": install_line(framework),
        "INSTALL_NOTE": _install_note(framework),
        "ADAPTER_NOTE": _adapter_note(framework),
        "FIXTURES_NOTE": _fixtures_note(pack, len(pack_fixtures)),
        "NEXT_NOTE": _next_note(pack),
    }
    fixture = "first_case_custom.yaml.tmpl" if framework == "custom" else "first_case_model.yaml.tmpl"
    workflow = "workflow_http.yml.tmpl" if framework == "http" else "workflow.yml.tmpl"
    files: dict[Path, str] = {}
    if framework in AGENT_TEMPLATES:
        files[AGENT] = render(template(AGENT_TEMPLATES[framework]), values)
    if pack is None:
        files[FIXTURE] = render(template(fixture), values)
    else:
        for path in pack_fixtures:
            files[FIXTURES_DIR / path.name] = path.read_text(encoding="utf-8")
    files[WORKFLOW] = render(template(workflow), values)
    files[NOTES] = render(template("AGENT_EVAL.md.tmpl"), values)
    if pack is not None and (pack / PACK_WORLD).is_file():
        files[WORLD] = (pack / PACK_WORLD).read_text(encoding="utf-8")
    return files


def init_project(
    directory: Path,
    framework: str,
    name: str | None = None,
    *,
    force: bool = False,
    pack: str | None = None,
) -> Scaffold:
    """Write the scaffold into `directory` (created if missing) and freeze the suite; refuse to overwrite.

    `pack` names a fixture pack (`packs/<domain>` or a directory with `fixtures/*.yaml`) whose fixtures
    are copied in place of the first fixture and frozen into the suite.
    """
    name = slug(name or directory.resolve().name)
    source = pack_dir(pack) if pack else None
    files = plan(framework, name, source)
    existing = _check_overwrite(directory, [*files, SUITE], force)
    fixtures = sorted(p for p in files if p.parent == FIXTURES_DIR)
    order = [p for p in (AGENT, *fixtures, SUITE, WORKFLOW, NOTES, WORLD) if p in files or p == SUITE]
    for path in order:
        if path == SUITE:
            continue
        full = directory / path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(files[path], encoding="utf-8")
    freeze(directory / FIXTURES_DIR, directory / SUITE)
    prefix = "" if directory == Path(".") else f"cd {directory} && "
    return Scaffold(
        directory=directory,
        framework=framework,
        name=name,
        written=tuple(directory / p for p in order),
        overwritten=tuple(directory / p for p in existing),
        next_command=f"{prefix}agent-eval doctor {target_for(framework)}",
        pack=source,
    )


def _check_overwrite(directory: Path, paths: list[Path], force: bool) -> list[Path]:
    existing = [p for p in paths if (directory / p).exists()]
    if existing and not force:
        listed = ", ".join(str(directory / p) for p in existing)
        raise InitError(f"refusing to overwrite {listed}; pass --force to replace them")
    return existing


def init_coding_agent(directory: Path, agent: str, *, force: bool = False) -> Scaffold:
    """Copy the command-mode fixtures and instructions without creating a workflow."""
    if agent not in CLI_FRAMEWORKS:
        raise InitError(f"unknown coding agent {agent!r}")
    module = agent.replace("-", "_")
    root = resources.files("agent_eval.coding_agents").joinpath("fixtures")
    files = {
        FIXTURES_DIR / group / entry.name: entry.read_text(encoding="utf-8")
        for group in ("standard", "confirm", "quality")
        for entry in sorted(root.joinpath(group).iterdir(), key=lambda p: p.name)
        if entry.name.endswith(".yaml")
    }
    # Fresh workspaces and unactivated venvs cannot rely on PATH for either Python.
    # Quote the inner interpreter for Command's shlex.split, then --cmd for the shell.
    python = shlex.quote(sys.executable)
    cli = Path(sys.executable).with_name("agent-eval")
    harness = shlex.quote(str(cli)) if cli.is_file() else f"{python} -m agent_eval"
    command = shlex.quote(f"{python} -m agent_eval.coding_agents.{module} {{task}}")
    target = f"--cmd {command} --workspace fresh"
    doctor = f"{harness} doctor {target} --timeout 180"
    commands = [doctor]
    for confirm, group in enumerate(("standard", "confirm")):
        commands.append(
            f"{harness} run {target} --env CC_CONFIRM={confirm} --fixtures fixtures/{group} "
            f"--repeat 3 --timeout 180 --judge none --report out/{agent}-{group}"
        )
    files[NOTES] = template(f"{module}.md.tmpl").replace("__COMMANDS__", "\n".join(commands))
    existing = _check_overwrite(directory, list(files), force)
    for path, content in files.items():
        full = directory / path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(content, encoding="utf-8")
    prefix = "" if directory == Path(".") else f"cd {shlex.quote(str(directory))} && "
    return Scaffold(
        directory=directory,
        framework=agent,
        name=agent,
        written=tuple(directory / p for p in files),
        overwritten=tuple(directory / p for p in existing),
        next_command=prefix + doctor,
    )
