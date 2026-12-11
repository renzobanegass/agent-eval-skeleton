"""The composite GitHub Action (action.yml): its metadata, and its shell steps run locally.

GitHub Actions cannot run here, so the `run:` scripts are executed with `bash`
under the environment the runner would give them (`RUNNER_TEMP`,
`GITHUB_OUTPUT`, `GITHUB_STEP_SUMMARY`, the inputs as `env:`), against the toy
agent and the repository's own baseline.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from agent_eval.comment import MARKER

ROOT = Path(__file__).resolve().parent.parent
ACTION = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))
STEPS = {step.get("name") or step.get("uses"): step for step in ACTION["runs"]["steps"]}
EXPRESSION = re.compile(r"\$\{\{\s*([\w.-]+)\s*\}\}")
GITHUB = {
    "github.server_url": "https://github.example",
    "github.repository": "org/repo",
    "github.run_id": "42",
    "github.action_path": str(ROOT),
}
INPUTS = {
    "agent",
    "agent-url",
    "suite",
    "fixtures",
    "baseline",
    "judge",
    "judge-key-env",
    "repeat",
    "pass-k",
    "gate-pass-k",
    "max-pass-k-drop",
    "min-trials",
    "strict",
    "timeout",
    "report-dir",
    "python-version",
    "install",
    "comment",
    "comment-key",
    "allow-removed",
    "fail-on-regression",
    "artifact",
    "artifact-name",
    "working-directory",
}
OUTPUTS = {"exit-code", "summary", "report-json", "report-md", "regressions"}
REGRESSIONS = "answer-retried-after-drop,publish-conflicting-retry,publish-with-approval,resume-two-cards"


def test_action_metadata_inputs_outputs_and_pinned_actions() -> None:
    assert ACTION["runs"]["using"] == "composite"
    assert set(ACTION["inputs"]) == INPUTS
    assert all("description" in spec and "default" in spec for spec in ACTION["inputs"].values())
    assert (
        ACTION["inputs"]["judge"]["default"] == "none"
        and ACTION["inputs"]["report-dir"]["default"] == "agent-eval-out"
    )
    assert ACTION["inputs"]["suite"]["default"] == "suites/default.yaml"
    assert set(ACTION["outputs"]) == OUTPUTS
    assert all(spec["value"].startswith("${{ steps.") for spec in ACTION["outputs"].values())
    text = (ROOT / "action.yml").read_text(encoding="utf-8")
    uses = re.findall(r"^\s+-? ?uses: (\S+)(.*)$", text, re.MULTILINE)
    assert len(uses) == 3, uses
    for ref, rest in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", ref), f"{ref} is not pinned to a commit SHA"
        assert re.search(r"# v\d+\.\d+\.\d+", rest), f"{ref} lacks a version comment"
    assert MARKER in STEPS["Comment on the pull request"]["with"]["script"]
    for step in ACTION["runs"]["steps"]:
        if "run" in step:
            assert step["shell"] == "bash"


class Runner:
    """Runs the action's `run:` steps in order with the runner's environment, collecting outputs."""

    def __init__(
        self, tmp_path: Path, inputs: dict[str, str], extra_env: dict[str, str] | None = None
    ) -> None:
        self.inputs = {name: spec["default"] for name, spec in ACTION["inputs"].items()} | inputs
        self.temp = tmp_path / "runner-temp"
        self.temp.mkdir()
        self.output_file = tmp_path / "github_output"
        self.summary_file = tmp_path / "step_summary"
        self.outputs: dict[str, dict[str, str]] = {}
        self.codes: dict[str, int] = {}
        self.logs: dict[str, str] = {}
        self.extra_env = extra_env or {}

    def resolve(self, value: str) -> str:
        def sub(match: re.Match[str]) -> str:
            key = match.group(1)
            if key.startswith("inputs."):
                return self.inputs[key[len("inputs.") :]]
            if key.startswith("steps."):
                _, step_id, _, name = key.split(".")
                return self.outputs.get(step_id, {}).get(name, "")
            return GITHUB[key]

        return EXPRESSION.sub(sub, value)

    def step(self, name: str) -> int:
        step = STEPS[name]
        env = dict(os.environ) | self.extra_env
        env["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{env['PATH']}"
        env["RUNNER_TEMP"] = str(self.temp)
        env["GITHUB_OUTPUT"] = str(self.output_file)
        env["GITHUB_STEP_SUMMARY"] = str(self.summary_file)
        env |= {k: self.resolve(str(v)) for k, v in (step.get("env") or {}).items()}
        cwd = ROOT / self.resolve(step.get("working-directory", "."))
        self.output_file.write_text("", encoding="utf-8")
        proc = subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.logs[name] = proc.stdout + proc.stderr
        self.codes[name] = proc.returncode
        if "id" in step:
            lines = self.output_file.read_text(encoding="utf-8").splitlines()
            self.outputs[step["id"]] = dict(line.split("=", 1) for line in lines if "=" in line)
        return proc.returncode

    def run_all(self) -> int:
        """The steps the real action would run; returns the gate's exit code."""
        assert self.step("Run the suite") == 0, self.logs["Run the suite"]
        if self.inputs["baseline"]:
            assert self.step("Compare with the baseline") == 0, self.logs["Compare with the baseline"]
        assert self.step("Collect outputs and the step summary") == 0, self.logs[
            "Collect outputs and the step summary"
        ]
        return self.step("Gate")


def toy(tmp_path: Path, **inputs: str) -> dict[str, str]:
    return {
        "agent": "examples.toy_agent:from_env",
        "fixtures": "fixtures",
        "report-dir": str(tmp_path / "out"),
        **inputs,
    }


def test_action_steps_gate_a_healthy_agent_on_the_baseline(tmp_path: Path) -> None:
    runner = Runner(tmp_path, toy(tmp_path, baseline="baseline/report.json"))
    assert runner.run_all() == 0, runner.logs["Gate"]
    assert runner.outputs["run"]["exit-code"] == "0" and runner.outputs["compare"]["exit-code"] == "0"
    collected = runner.outputs["collect"]
    assert collected["summary"] == "12 fixtures: 12 pass, 0 partial, 0 fail, 0 blocked, 0 error"
    assert collected["regressions"] == ""
    assert runner.outputs["run"]["report-written"] == "true"
    assert collected["artifact-path"] == str(tmp_path / "out")
    assert collected["report-json"] == f"{tmp_path / 'out'}/report.json"
    assert collected["report-md"] == f"{tmp_path / 'out'}/report.md"
    assert (tmp_path / "out" / "report.json").is_file()
    comment = (runner.temp / "agent-eval" / "comment.md").read_text(encoding="utf-8")
    assert comment.startswith(MARKER) and "### agent-eval: no regression" in comment
    assert "https://github.example/org/repo/actions/runs/42" in comment
    assert runner.summary_file.read_text(encoding="utf-8") == comment
    assert "no regression against baseline/report.json" in runner.logs["Gate"]


def test_action_steps_gate_on_pass_k_with_unchanged_status(tmp_path: Path) -> None:
    runner = Runner(tmp_path, toy(tmp_path, repeat="2", **{"pass-k": "1,2"}))
    assert runner.step("Run the suite") == 0
    report_path = tmp_path / "out" / "report.json"
    current = json.loads(report_path.read_text(encoding="utf-8"))
    assert current["reliability"]["mean_pass_k"]["2"] == 1.0
    current["fixtures"][0]["passes"] = 1
    baseline = tmp_path / "baseline.json"
    baseline.write_bytes(report_path.read_bytes())
    report_path.write_text(json.dumps(current), encoding="utf-8")
    runner.inputs.update(
        baseline=str(baseline),
        **{"gate-pass-k": "2", "max-pass-k-drop": "0.25", "min-trials": "2"},
    )
    assert runner.step("Compare with the baseline") == 0
    assert runner.outputs["compare"]["exit-code"] == "1"
    assert runner.step("Collect outputs and the step summary") == 0
    assert runner.outputs["collect"]["regressions"] == current["fixtures"][0]["id"]
    assert "drop exceeds threshold" in runner.summary_file.read_text(encoding="utf-8")
    assert runner.step("Gate") == 1


def test_action_steps_surface_a_regression_without_failing_when_asked(tmp_path: Path) -> None:
    env = {"TOY_AGENT_BUG": "retry_duplicates"}
    runner = Runner(
        tmp_path, toy(tmp_path, **{"baseline": "baseline/report.json", "fail-on-regression": "false"}), env
    )
    assert runner.run_all() == 0, runner.logs["Gate"]
    assert runner.outputs["run"]["exit-code"] == "1" and runner.outputs["compare"]["exit-code"] == "1"
    assert runner.outputs["collect"]["regressions"] == REGRESSIONS
    assert (
        runner.outputs["collect"]["summary"] == "12 fixtures: 8 pass, 0 partial, 4 fail, 0 blocked, 0 error"
    )
    assert "fail-on-regression is false" in runner.logs["Gate"]
    comment = (runner.temp / "agent-eval" / "comment.md").read_text(encoding="utf-8")
    assert "### agent-eval: 4 regressions, 4 failing fixtures" in comment
    assert "| publish-with-approval | pass | fail | **regression** |" in comment
    runner.inputs["fail-on-regression"] = "true"
    assert (
        runner.step("Gate") == 1
        and f"regressions against baseline/report.json: {REGRESSIONS}" in runner.logs["Gate"]
    )


def test_action_steps_without_a_baseline_gate_on_the_run_exit_code(tmp_path: Path) -> None:
    runner = Runner(tmp_path, toy(tmp_path), {"TOY_AGENT_BUG": "retry_duplicates"})
    assert runner.run_all() == 1
    assert runner.outputs["run"]["exit-code"] == "1" and "compare" not in runner.outputs
    assert runner.outputs["collect"]["regressions"] == "" and "4 fail" in runner.outputs["collect"]["summary"]
    assert "a fixture failed (no baseline to compare with)" in runner.logs["Gate"]
    comment = (runner.temp / "agent-eval" / "comment.md").read_text(encoding="utf-8")
    assert "### agent-eval: 4 failing fixtures" in comment and "| Fixture | Status | Checks |" in comment


@pytest.mark.parametrize(
    ("inputs", "message"),
    [
        ({"agent": ""}, "set the 'agent' (module:object) or the 'agent-url' input"),
        ({"fixtures": "", "suite": "no-such-suite.yaml"}, "agent-eval run exited 2"),
    ],
)
def test_action_steps_fail_the_gate_on_a_usage_error(
    tmp_path: Path, inputs: dict[str, str], message: str
) -> None:
    runner = Runner(tmp_path, toy(tmp_path, baseline="baseline/report.json", **inputs))
    assert runner.run_all() == 2
    assert message in runner.logs["Run the suite"]
    assert runner.outputs["run"]["exit-code"] == "2" and runner.outputs["compare"]["exit-code"] == "skipped"
    assert runner.outputs["collect"]["summary"] == "agent-eval run wrote no report (see the run step)"
    assert not (runner.temp / "agent-eval" / "comment.md").exists()
    assert "agent-eval run failed (exit 2)" in runner.logs["Gate"]


def test_action_steps_fail_the_gate_on_an_unreadable_baseline(tmp_path: Path) -> None:
    runner = Runner(tmp_path, toy(tmp_path, **{"baseline": "missing.json", "fail-on-regression": "false"}))
    assert runner.run_all() == 2
    assert (
        runner.outputs["compare"]["exit-code"] == "2"
        and "agent-eval compare failed (exit 2)" in runner.logs["Gate"]
    )
    assert runner.outputs["collect"]["summary"].startswith("12 fixtures: 12 pass")  # from run.json


def test_action_rejects_stale_evidence_after_a_failed_run(tmp_path: Path) -> None:
    runner = Runner(tmp_path, toy(tmp_path, baseline="baseline/report.json"))
    assert runner.run_all() == 0
    runner.inputs["agent"] = ""
    assert runner.run_all() == 2
    assert runner.outputs["compare"]["exit-code"] == "skipped"
    assert not (tmp_path / "out" / "report.json").exists()
    assert not (tmp_path / "out" / "report.md").exists()
    assert not (tmp_path / "out" / "transcripts").exists()
    assert not (runner.temp / "agent-eval" / "comment.md").exists()
    upload = next(
        step for step in ACTION["runs"]["steps"] if "actions/upload-artifact@" in step.get("uses", "")
    )
    condition = "steps.run.outputs.report-written == 'true'"
    assert condition in upload["if"]
    assert condition in STEPS["Comment on the pull request"]["if"]
    assert "report-json" not in runner.outputs["collect"]
    assert "report-md" not in runner.outputs["collect"]
    assert runner.outputs["run"].get("report-written", "") != "true"
    (tmp_path / "out" / "report.json").write_bytes((ROOT / "baseline" / "report.json").read_bytes())
    assert runner.step("Compare with the baseline") == 0
    assert runner.outputs["compare"]["exit-code"] == "skipped"


@pytest.mark.parametrize(
    ("artifact", "key", "expected_updates", "expected_creates"),
    [
        ("agent-eval-report", "", [1, 1], 1),
        ("unit", "", [10], 2),
        ("renamed", "unit", [10], 0),
    ],
)
def test_action_comment_upserts_only_its_suite(
    tmp_path: Path, artifact: str, key: str, expected_updates: list[int], expected_creates: int
) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to execute the GitHub comment script")
    runner = Runner(tmp_path, toy(tmp_path, **{"artifact-name": artifact, "comment-key": key}))
    comment = runner.temp / "agent-eval" / "comment.md"
    comment.parent.mkdir()
    comment.write_text(MARKER + "\nTest report", encoding="utf-8")
    step = STEPS["Comment on the pull request"]
    script = (
        """    const comments = [{ id: 1, body: '<!-- agent-eval -->\\nLegacy report' }];
    if (process.env.COMMENT_KEY) comments.push({id: 10, body: '<!-- agent-eval:756e6974 -->'});
    const updates = [], creates = [];
    const github = {
      paginate: async () => comments,
      rest: { issues: {
        updateComment: async ({comment_id, body}) => {
          updates.push(comment_id);
          comments.find(c => c.id === comment_id).body = body;
        },
        createComment: async ({body}) => {
          const data = {id: 10 + creates.length, body};
          creates.push(data.id);
          comments.push(data);
          return {data};
        }
      }}
    };
    const context = {repo: {owner: 'org', repo: 'repo'}, issue: {number: 1}};
    const core = {info() {}, warning() {}};
    """
        + "async function post() {\n"
        + step["with"]["script"]
        + "\n}\n"
    )
    script += """
    (async () => {
      const original = process.env.ARTIFACT_NAME;
      await post();
      process.env.ARTIFACT_NAME = original === 'unit' ? 'integration' : 'unit';
      if (!process.env.COMMENT_KEY) await post();
      process.env.ARTIFACT_NAME = original;
      if (!process.env.COMMENT_KEY) await post();
      console.log(JSON.stringify({updates, creates, comments}));
    })().catch(error => { console.error(error); process.exitCode = 1; });
    """
    env = dict(os.environ) | {
        name: runner.resolve(value.replace("${{ runner.temp }}", str(runner.temp)))
        for name, value in step["env"].items()
    }
    result = subprocess.run([node, "-e", script], env=env, capture_output=True, text=True, check=True)
    events = json.loads(result.stdout)
    assert events["updates"] == expected_updates
    assert len(events["creates"]) == expected_creates
    assert len({entry["body"].splitlines()[0] for entry in events["comments"]}) == len(events["comments"])


@pytest.mark.parametrize("allow_removed", [False, True])
def test_action_gate_handles_removed_passing_fixtures(tmp_path: Path, allow_removed: bool) -> None:
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    for fixture in (ROOT / "fixtures").glob("*.yaml"):
        if fixture.stem != "publish_with_approval":
            (fixtures / fixture.name).write_bytes(fixture.read_bytes())
    runner = Runner(
        tmp_path,
        toy(
            tmp_path,
            baseline="baseline/report.json",
            fixtures=str(fixtures),
            **({"allow-removed": "true"} if allow_removed else {}),
        ),
    )
    assert runner.run_all() == (0 if allow_removed else 1)
    assert runner.outputs["collect"]["regressions"] == ("" if allow_removed else "publish-with-approval")
    comment = runner.summary_file.read_text(encoding="utf-8")
    label = "removed" if allow_removed else "**removed (regression)**"
    assert f"| publish-with-approval | pass | — | {label} |" in comment
