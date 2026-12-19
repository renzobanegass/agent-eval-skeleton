"""Measure submitted reviews and tests while the final workspace still exists."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from typing import Any

from agent_eval.fixtures import SEVERITIES, Mutant, Mutation, Region, Review


def _read_findings(path: Path) -> list[dict[str, Any]]:
    items = json.loads(path.read_text("utf-8"))
    if not isinstance(items, list):
        raise ValueError("expected a JSON list")
    for index, item in enumerate(items):
        if (
            not isinstance(item, dict)
            or set(item) != {"file", "line", "severity", "title", "explanation"}
            or any(
                not isinstance(item[k], str) or not item[k].strip() for k in ("file", "title", "explanation")
            )
            or type(item["line"]) is not int
            or item["line"] < 1
            or item["severity"] not in SEVERITIES
        ):
            raise ValueError(
                f"finding {index + 1} needs file, positive integer line, severity "
                "(blocker/major/minor/nit), title and explanation"
            )
    return items


def review_result(root: Path, files: dict[str, str], spec: Review) -> dict[str, Any]:
    """Match findings one-to-one, allowing reassignment for overlapping ranges."""
    error = None
    findings = []
    if spec.findings_file not in files:
        error = f"missing {spec.findings_file}"
    else:
        try:
            findings = _read_findings(root / spec.findings_file)
        except (ValueError, RecursionError) as exc:
            error = f"malformed {spec.findings_file}: {exc}"

    def near(item: dict[str, Any], region: Region) -> bool:
        return bool(
            item["file"] == region.file
            and region.start - spec.line_tolerance <= item["line"] <= region.end + spec.line_tolerance
        )

    hits = {}
    candidates = {}
    for index, item in enumerate(findings):
        decoys = [r.id for r in spec.decoys if near(item, r)]
        if decoys:
            hits[index] = decoys
        else:
            candidates[index] = [
                r.id
                for r in spec.planted
                if near(item, r) and SEVERITIES.index(item["severity"]) >= SEVERITIES.index(r.min_severity)
            ]

    matches: dict[str, int] = {}

    def assign(index: int, visited: set[str]) -> bool:
        for name in candidates[index]:
            if name in visited:
                continue
            visited.add(name)
            if name not in matches or assign(matches[name], visited):
                matches[name] = index
                return True
        return False

    for i in sorted(candidates, key=lambda i: SEVERITIES.index(findings[i]["severity"]), reverse=True):
        assign(i, set())
    false = [
        item
        for i, item in enumerate(findings)
        if i in hits or (i not in matches.values() and item["severity"] in ("major", "blocker"))
    ]
    recall = len(matches) / len(spec.planted) if spec.planted else 1.0
    return dict(
        passed=not error and recall >= spec.min_recall and len(false) <= spec.max_false_positives,
        error=error,
        found=[r.id for r in spec.planted if r.id in matches],
        missed=[r.id for r in spec.planted if r.id not in matches],
        recall=recall,
        false_positives=false,
        decoy_hits=[dict(ids=ids, finding=findings[i]) for i, ids in hits.items()],
    )


def _trial(root: Path, files: dict[str, str], spec: Mutation, mutant: Mutant | None) -> str:
    with TemporaryDirectory() as folder, TemporaryFile() as log:
        work = Path(folder)
        for name in files:
            path = Path(name)
            if "__pycache__" in path.parts or path.suffix in (".pyc", ".pyo"):
                continue
            target = work / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / path, target)
        if mutant:
            target = work / mutant.file
            source = target.read_text("utf-8")
            target.write_text(source.replace(mutant.old, mutant.new, 1), "utf-8")
        args = list(spec.test_command)
        if args[0] in ("python", "python3", "{python}"):
            args[0] = sys.executable
        env = {
            "PATH": os.defpath,
            "HOME": folder,
            "TMPDIR": folder,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        }
        with subprocess.Popen(
            args,
            cwd=work,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        ) as process:
            try:
                code = process.wait(timeout=spec.timeout_s)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                return "timeout"
        if "unittest" in args:
            log.seek(max(0, log.tell() - 8192))
            output = log.read()
            if b"Ran 0 tests in " in output or (
                not code and not re.search(rb"Ran [1-9][0-9]* tests? in ", output)
            ):
                return "no tests found"
        return "failed" if code else "passed"


def mutation_result(root: Path, files: dict[str, str], spec: Mutation) -> dict[str, Any]:
    """Run the original first, then isolate every replacement in a new copy."""
    survived: list[str] = []
    killed: list[str] = []
    timeouts: list[str] = []
    result: dict[str, Any] = dict(
        passed=False, killed=killed, survived=survived, timeouts=timeouts, kill_rate=None
    )
    try:
        for arg in spec.test_command[1:]:
            if arg.endswith(".py") and not arg.startswith("-") and Path(arg).as_posix() not in files:
                return dict(result, error=f"tests fail on the original code (missing test file {arg})")
        for mutant in spec.mutants:
            if mutant.file not in files or (root / mutant.file).read_text("utf-8").count(mutant.old) != 1:
                return dict(result, error=f"cannot apply {mutant.id} to {mutant.file}")
        original = _trial(root, files, spec, None)
        if original != "passed":
            if original == "timeout":
                timeouts.append("original")
            return dict(result, error=f"tests fail on the original code ({original})")
        for mutant in spec.mutants:
            status = _trial(root, files, spec, mutant)
            if status == "timeout":
                timeouts.append(mutant.id)
            elif status == "failed":
                killed.append(mutant.id)
            else:
                survived.append(mutant.id)
    except (OSError, ValueError) as exc:
        return dict(result, error=f"cannot run mutation tests: {exc}")
    rate = len(killed) / len(spec.mutants)
    return dict(result, kill_rate=rate, passed=rate >= spec.min_kill_rate)
