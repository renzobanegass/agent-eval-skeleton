"""Suite manifests: a named, versioned list of fixtures pinned by (version, sha256).

A manifest makes "which cases did this report measure" a checkable fact. Any
edit to a pinned fixture must come with a `version` bump, otherwise `run
--suite` and `validate --suite` refuse to proceed (exit 2): an edited fixture
can turn a regression green silently, and nobody reads YAML diffs in CI.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from agent_eval.fixtures import Fixture, FixtureError, _check_duplicates, load_fixture, load_fixtures


@dataclass(frozen=True)
class SuiteEntry:
    """One pinned fixture: where it is, its id, and the (version, sha256) pair the suite accepts."""

    path: str  # relative to the manifest's directory, POSIX separators
    id: str
    version: int
    sha256: str


@dataclass(frozen=True)
class Suite:
    """A loaded `suites/<name>.yaml` manifest."""

    name: str
    version: int
    fixtures: tuple[SuiteEntry, ...]
    path: Path

    def resolve(self, entry: SuiteEntry) -> Path:
        """The absolute path of a pinned fixture (entries are relative to the manifest)."""
        return (self.path.parent / entry.path).resolve()


def _relative(target: Path, base: Path) -> str:
    try:
        return target.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return Path(os.path.relpath(target.resolve(), base.resolve())).as_posix()


def freeze(fixtures_dir: Path, out: Path, name: str | None = None) -> Suite:
    """Write a manifest for every fixture in `fixtures_dir`; bumps the version when the list changed."""
    fixtures = load_fixtures(fixtures_dir)
    entries = tuple(SuiteEntry(_relative(f.path, out.parent), f.id, f.version, f.sha256) for f in fixtures)
    version = 1
    if out.exists():
        previous = load_suite(out)
        name = name or previous.name
        version = previous.version + (1 if previous.fixtures != entries else 0)
    suite = Suite(name or out.stem, version, entries, out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(yaml.safe_dump(suite_to_dict(suite), sort_keys=False), encoding="utf-8")
    return suite


def suite_to_dict(suite: Suite) -> dict[str, Any]:
    """The YAML-ready mapping `freeze` writes (`path` is omitted, it is where the file lives)."""
    return {
        "name": suite.name,
        "version": suite.version,
        "fixtures": [
            {"path": e.path, "id": e.id, "version": e.version, "sha256": e.sha256} for e in suite.fixtures
        ],
    }


def load_suite(path: Path) -> Suite:
    """Parse a manifest; malformed manifests raise FixtureError (the CLI maps it to exit 2)."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise FixtureError(f"{path}: invalid YAML: {exc}") from exc
    if not isinstance(raw, dict) or set(raw) - {"name", "version", "fixtures"}:
        raise FixtureError(f"{path}: a suite is a mapping with keys name, version, fixtures")
    name, version, items = raw.get("name"), raw.get("version"), raw.get("fixtures")
    if not isinstance(name, str) or not name.strip():
        raise FixtureError(f"{path}: name must be a non-empty string")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise FixtureError(f"{path}: version must be a positive integer")
    if not isinstance(items, list) or not items:
        raise FixtureError(f"{path}: fixtures must be a non-empty list")
    entries = []
    for index, item in enumerate(items):
        where = f"{path}: fixtures[{index}]"
        if not isinstance(item, dict) or set(item) != {"path", "id", "version", "sha256"}:
            raise FixtureError(f"{where} must have exactly the keys path, id, version, sha256")
        if not all(isinstance(item[k], str) and item[k] for k in ("path", "id", "sha256")):
            raise FixtureError(f"{where}: path, id and sha256 must be non-empty strings")
        if isinstance(item["version"], bool) or not isinstance(item["version"], int) or item["version"] < 1:
            raise FixtureError(f"{where}: version must be a positive integer")
        entries.append(SuiteEntry(item["path"], item["id"], item["version"], item["sha256"]))
    return Suite(name.strip(), version, tuple(entries), path)


def load_suite_fixtures(path: Path) -> tuple[Suite, list[Fixture]]:
    """Load the manifest and its fixtures; refuse any fixture that changed without a version bump."""
    suite = load_suite(path)
    fixtures: list[Fixture] = []
    problems: list[str] = []
    for entry in suite.fixtures:
        fixture_path = suite.resolve(entry)
        if not fixture_path.is_file():
            problems.append(f"{entry.id}: {entry.path} is missing")
            continue
        fixture = load_fixture(fixture_path)
        if fixture.id != entry.id:
            problems.append(f"{entry.path}: id is {fixture.id!r}, the suite pins {entry.id!r}")
        elif fixture.sha256 != entry.sha256 and fixture.version <= entry.version:
            problems.append(
                f"{entry.id}: content changed but version is still {fixture.version}; "
                f"bump `version` or re-freeze the suite"
            )
        fixtures.append(fixture)
    if problems:
        raise FixtureError(
            f"suite {suite.name} v{suite.version} ({path}) does not match its fixtures:\n  "
            + "\n  ".join(problems)
        )
    _check_duplicates(fixtures)
    return suite, sorted(fixtures, key=lambda f: f.id)
