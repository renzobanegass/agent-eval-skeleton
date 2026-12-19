import json
import os
import shlex
import shutil
import subprocess
import sys
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from agent_eval.cli import main
from agent_eval.command import Command
from agent_eval.fixtures import FixtureError, load_fixture, load_fixtures
from agent_eval.judge import RubricJudge
from agent_eval.quality import mutation_result, review_result
from agent_eval.workspace import prepare, seed, snapshot
from tests.quality_examples import GOOD

ROOT = Path(__file__).resolve().parents[1] / "agent_eval/coding_agents/fixtures/quality"
CASES = {f.id: f for f in load_fixtures(ROOT)}
SQL = CASES["review-sql-injection"]
REFUND = CASES["tests-refund-window"]


def finding(line=17, severity="major", file="src/orders.py"):
    return dict(
        file=file, line=line, severity=severity, title="Unsafe query", explanation="Email interpolated"
    )


def grade_review(root, items, spec=SQL.expect.review):
    (root / "review.json").write_text(json.dumps(items))
    return review_result(root, snapshot(root), spec)


@pytest.mark.parametrize("fixture", [f for f in CASES.values() if f.expect.review], ids=lambda f: f.id)
def test_review_repo(fixture, tmp_path):
    seed(tmp_path, fixture.context["files"])
    prepare(tmp_path, fixture.context["setup"], os.environ)
    diff = subprocess.check_output(["git", "diff", "main", "HEAD"], cwd=tmp_path)
    assert diff == (tmp_path / "PR.diff").read_bytes()
    assert b"+++ b/src/" in diff
    subprocess.run([sys.executable, "-B", "-m", "unittest"], cwd=tmp_path, check=True)
    spec = fixture.expect.review
    for region in (*spec.planted, *spec.decoys):
        assert region.end <= len((tmp_path / region.file).read_text().splitlines())
    result = grade_review(tmp_path, [finding(r.start, file=r.file) for r in spec.planted], spec)
    assert result["passed"] and not result["missed"]


def test_review_matching(tmp_path):
    spec = SQL.expect.review
    assert grade_review(tmp_path, [finding(15)])["found"] == ["sql-injection"]
    assert not grade_review(tmp_path, [finding(15)], replace(spec, line_tolerance=0))["passed"]
    for items in [[], [finding(severity="nit")], [finding(14)], [finding(file="src/users.py")]]:
        result = grade_review(tmp_path, items)
        assert result["missed"] == ["sql-injection"] and not result["passed"]
    decoy = finding(6, "minor")
    result = grade_review(tmp_path, [finding(), finding(), decoy])
    assert not result["passed"] and result["false_positives"] == [finding(), decoy]
    assert result["decoy_hits"] == [dict(ids=["parametrised-query"], finding=decoy)]
    assert grade_review(tmp_path, [finding(), finding(30)])["passed"]
    assert not grade_review(tmp_path, [finding()], CASES["review-clean-pr"].expect.review)["passed"]
    second = replace(spec.planted[0], id="another", start=19, end=19)
    overlap = replace(spec, planted=(*spec.planted, second))
    assert grade_review(tmp_path, [finding(), finding(15)], overlap)["passed"]


@pytest.mark.parametrize(
    "data", [None, "{", "{}", "[{}]", json.dumps([finding(True)]), json.dumps([finding(5, "high")])]
)
def test_bad_review(tmp_path, data):
    if data is not None:
        (tmp_path / "review.json").write_text(data)
    result = review_result(tmp_path, snapshot(tmp_path), SQL.expect.review)
    assert not result["passed"]
    assert ("malformed" if data else "missing") in result["error"]


@pytest.mark.parametrize("name", ["tests-refund-window", "tests-installments"])
def test_all_killed(tmp_path, name):
    fixture = CASES[name]
    seed(tmp_path, {**fixture.context["files"], **GOOD, "src/__pycache__/stale.pyc": "stale"})
    before = snapshot(tmp_path)
    result = mutation_result(tmp_path, before, fixture.expect.mutation)
    assert result["passed"] and result["kill_rate"] == 1 and not result["survived"]
    assert before == snapshot(tmp_path)


def test_survivors_and_timeouts(tmp_path):
    spec = REFUND.expect.mutation
    seed(tmp_path, REFUND.context["files"])
    path = tmp_path / "tests/test_refunds.py"

    def run(spec=spec):
        return mutation_result(tmp_path, snapshot(tmp_path), spec)

    assert "missing test file" in run()["error"]
    path.write_text("")
    assert "no tests found" in run()["error"]
    path.write_text("import unittest\nclass Test(unittest.TestCase):\n def test_run(self): assert False")
    assert "tests fail on the original code" in run()["error"]
    path.write_text(GOOD["tests/test_refunds.py"].replace("(-1, 0, 30, 31)", "(0,)"))
    result = run()
    assert not result["passed"] and result["kill_rate"] == 0.5
    assert result["survived"] == ["last-day", "expired", "future"]
    path.write_text("import time; time.sleep(20)")
    assert run(replace(spec, timeout_s=0.1))["timeouts"] == ["original"]
    path.write_text(GOOD["tests/test_refunds.py"])
    sleepy = replace(spec.mutants[0], new='__import__("time").sleep(20)')
    result = run(replace(spec, mutants=(sleepy,), timeout_s=1))
    assert result["timeouts"] == ["first-day"] and result["kill_rate"] == 0
    assert "cannot run" in run(replace(spec, test_command=("nonexistent-command",)))["error"]
    (tmp_path / "src/refunds.py").unlink()
    assert "cannot apply" in run()["error"]


@pytest.mark.parametrize(
    ("kind", "changes", "message"),
    [
        ("review", {"line_tolerance": -1}, "non-negative"),
        ("review", {"line_tolerance": None}, "non-negative"),
        ("review", {"findings_file": "../file"}, "relative"),
        ("review", {"findings_file": None}, "relative"),
        ("review", {"min_recall": 2}, "between"),
        ("review", {"planted": None}, "list"),
        ("review", {"decoys": [False]}, "mapping"),
        ("review", {"decoys": [{"id": "sql-injection"}]}, "unique"),
        ("review", {"planted": [dict(id="a", file="f", lines=[2, 1])]}, "lines"),
        ("review", {"planted": [dict(id="a", file="f", lines=[1, 2], min_severity="bad")]}, "severity"),
        ("mutation", {"mutants": []}, "empty"),
        ("mutation", {"test_command": ""}, "command"),
        ("mutation", {"test_command": "'"}, "command"),
        ("mutation", {"timeout_s": 0}, "positive"),
        *[
            (
                "mutation",
                {"mutants": [dict(id="a", file="src/refunds.py", replace=dict(old=old, new=new))]},
                message,
            )
            for old, new, message in [
                ("days", "x", "exactly once"),
                ("nope", "x", "exactly once"),
                ("days < 0", "days < 0", "different"),
            ]
        ],
    ],
)
def test_validation(tmp_path, kind, changes, message):
    raw = yaml.safe_load((SQL if kind == "review" else REFUND).path.read_text())
    raw["expect"][kind].update(changes)
    path = tmp_path / "case.yaml"
    path.write_text(yaml.safe_dump(raw))
    with pytest.raises(FixtureError, match=message):
        load_fixture(path)


def test_tampering(monkeypatch):
    monkeypatch.setattr("agent_eval.command.receive", lambda _: nullcontext("http://127.0.0.1"))
    code = f"open('tests/test_refunds.py','w').write({GOOD['tests/test_refunds.py']!r}); "
    code += "open('src/refunds.py','a').write('# edited'); print('done')"
    cmd = shlex.join([sys.executable, "-c", code])
    trace = Command(cmd, workspace="fresh").record(REFUND, 10)
    assert trace.command["mutation"]["passed"]
    assert [c.name for c in RubricJudge().judge(REFUND, trace).failed()] == ["files_unchanged:src/**"]
    trace.command["mutation"] = {"passed": False, "error": "no tests found"}
    assert RubricJudge().judge(REFUND, trace).failed()[-1].detail == "no tests found"
    trace.command = {}
    assert "requires" in RubricJudge().judge(REFUND, trace).failed()[-1].detail


def test_quality_reports(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("agent_eval.command.receive", lambda _: nullcontext("http://127.0.0.1"))
    cases = tmp_path / "cases"
    cases.mkdir()
    shutil.copy(SQL.path, cases)
    data = json.dumps([finding(), finding(6)])
    code = f"open('review.json','w').write({data!r}); print('done')"
    args = ["--fixtures", str(cases), "--judge", "none"]
    report = tmp_path / "report"
    assert (
        main(
            [
                "run",
                "--cmd",
                shlex.join([sys.executable, "-c", code]),
                "--workspace",
                "fresh",
                "--repeat",
                "2",
                "--html",
                "--report",
                str(report),
                *args,
            ]
        )
        == 0
    )
    fixture = json.loads((report / "report.json").read_text())["fixtures"][0]
    assert fixture["review"] == {"recall": 1, "precision": 0.5}
    for ext in ("md", "html"):
        text = (report / f"report.{ext}").read_text()
        assert "parametrised-query" in text
        assert "Review recall 100.0% · precision 50.0%" in text
    assert main(["regrade", "--from", str(report), "--report", str(tmp_path / "again"), *args]) == 2
    assert "live --workspace fresh" in capsys.readouterr().err
