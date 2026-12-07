# Contributing

Small project, small rules. The one that matters: **the README promises
nothing the harness does not check.** If you add a rule to the docs, add the
check; if you cannot, drop the rule.

## Development setup

```bash
git clone https://github.com/renzobanegass/agent-eval-skeleton
cd agent-eval-skeleton
uv venv --python 3.12 .venv && source .venv/bin/activate
uv pip install -e ".[dev]"            # add ",pydantic" / ",openai-agents" to work on a framework example
pre-commit install                    # optional: ruff + ruff-format + mypy on commit
```

Plain `python -m venv .venv && pip install -e ".[dev]"` works too. Python 3.11,
3.12 and 3.13 are supported and CI runs all three.

## Checks

```bash
ruff check .                      # lint; `ruff format .` formats
mypy --strict agent_eval          # the library is typed strictly; examples/tests are not checked
pytest -q                         # ~400 tests, about 90 s; -m "not slow" skips the build test
pytest -q --cov                   # the same plus coverage of agent_eval/; fails under pyproject's fail_under
python -m build && twine check dist/*
```

`ci.yml` runs exactly these (coverage on the Python 3.12 job only; the total
goes to the job summary and `htmlcov/` is uploaded as an artifact). The
measured number lives in `docs/coverage.md` and the README; when you raise
coverage, re-measure (`pytest -q -m "not slow" --cov --cov-report=json`),
update both and set `fail_under` two points below the new total. The
TypeScript kit is measured with `npx vitest run packages/adapter-kit
--coverage` from `adapters/typescript/`; its thresholds are in
`vitest.config.ts`. `evals.yml` additionally starts the toy agent,
runs `doctor`, runs the suite, gates it with `compare` against
`baseline/report.json`, and proves a planted bug fails. Keep both green.

Runtime dependencies are `pyyaml` and `requests` and that is the list. New
behaviour needs stdlib or one of those two; if it genuinely needs more, open an
issue first.

## How to add things

### A check

Checks are pure functions over the recorded `Transcript` (and the `Fixture`).

- A **contract** check (something every agent must do regardless of fixture)
  goes in `agent_eval/contract.py`: append a `ContractCheck(name, passed,
  detail, severity)`; `severity` is `"hard"` or `"soft"`. Add its row to
  `docs/http-contract.md §5` and a test in `tests/test_contract.py` with a
  transcript that fails it and one that passes.
- A **rubric** check (driven by an `expect.*` key) goes in
  `agent_eval/judge.py` (`RubricJudge.judge`) with its key parsed and validated
  in `agent_eval/fixtures.py` (`_parse_expect`; unknown keys must stay
  rejected). Document the key in `docs/writing-fixtures.md §2` and add a
  malformed-value case to `tests/test_fixtures.py`.
- `detail` must let a reader understand the failure from `report.md` alone:
  quote the observed value, not just "mismatch".
- Reports must stay deterministic: no timestamps, no absolute paths, sorted
  ids. `tests/test_end_to_end.py::test_reports_are_byte_identical_across_runs`
  will tell you.

### A toy bug

The toy agent (`examples/toy_agent/agent.py`) has switchable bugs so the
fixtures have something to catch, and a meta-test asserts each bug trips
exactly the fixtures it should.

1. Add the name to `BUGS` and the one-line description in the module
   docstring.
2. Implement it with a `bug == "..."` branch; keep the healthy path untouched.
3. Add the expected `{fixture_id: {failed check names, "finding:<kind>"}}`
   map to `BUG_EXPECTATIONS` in `tests/test_end_to_end.py`.
   `test_every_toy_bug_has_an_expectation` fails until you do;
   `test_each_bug_trips_exactly_its_fixtures_in_process` fails if the bug
   trips anything else.
4. Add the row to the README's bug table.

A bug that no fixture catches is a finding about the suite: add the fixture or
the check first.

### A fixture

Read `docs/writing-fixtures.md` first (one behaviour per fixture, `behaviour`
names the behaviour, start from nothing, no secrets). Then:

1. Create `fixtures/<name>.yaml`; `agent-eval validate --fixtures fixtures/`.
2. Make the toy agent satisfy it on the healthy path (and, if the fixture
   exists to catch a bug, make exactly that bug fail it).
3. Run `agent-eval run --agent examples.toy_agent:ToyAgent --fixtures fixtures/
   --report out/healthy` and copy `out/healthy/report.json` to
   `baseline/report.json`; re-freeze `suites/default.yaml` with `agent-eval
   suite freeze --fixtures fixtures/ --out suites/default.yaml`.
4. Update the fixture count where the README and tests state it.

### Something in the contract

Changing `docs/http-contract.md` is a version bump of the protocol. Additions
must be optional and backwards compatible; anything else needs an issue and a
`### Changed` entry in `CHANGELOG.md` saying what breaks. The in-process
protocol (`agent_eval/protocol.py`), `HttpAgent`, the adapter kit, `doctor`
and both examples must move together.

## Pull request checklist

- [ ] `ruff check .`, `mypy --strict agent_eval`, `pytest -q` pass locally on
      one supported Python.
- [ ] New behaviour has a test; a new check has a failing-transcript test.
- [ ] `report.json` / `report.md` stay byte-identical across two runs.
- [ ] Docs updated in the same PR: README section, the relevant `docs/*.md`,
      `CHANGELOG.md` under *Unreleased*.
- [ ] `baseline/report.json` and `suites/default.yaml` regenerated if a
      fixture or the toy agent changed, in the same commit.
- [ ] No client, product or company names; no credentials in fixtures,
      transcripts or tests (the fixture loader rejects credential shapes, the
      tests should not try to work around it).
- [ ] Commit messages describe the change; no generated-by trailers.

## Releasing

1. Move *Unreleased* in `CHANGELOG.md` to a dated version heading and set
   `__version__` in `agent_eval/__init__.py` (the only place it lives;
   `tests/test_packaging.py` checks that).
2. `python -m build && twine check dist/*`.
3. Tag `vX.Y.Z` on `main` once `ci.yml`, `evals.yml`, `pydantic-ai-example.yml`,
   `langgraph-example.yml` and `openai-agents-example.yml` are green, and push the tag.
4. Create a GitHub release from the tag (paste the changelog entry as the
   notes). Publishing the release triggers `.github/workflows/publish.yml`,
   which builds the sdist and wheel, runs `twine check`, and uploads them to
   PyPI through trusted publishing (OIDC). No API token is stored anywhere;
   the `publish` job gets a short-lived token from PyPI in exchange for the
   workflow's identity. It can also be started by hand from the Actions tab
   (`workflow_dispatch`) to retry a failed upload.

### One-time setup for the owner

Done once, before the first release that should reach PyPI:

1. On pypi.org, logged in as the account that will own the package, open
   *Your account → Publishing* and add a **pending publisher** with
   project name `agent-eval-skeleton`, owner `renzobanegass`, repository
   `agent-eval-skeleton`, workflow `publish.yml`, environment `pypi`. The
   project is created on PyPI by the first successful upload.
2. In the GitHub repository, *Settings → Environments*, create an environment
   named `pypi`. Optionally restrict it to protected tags and add yourself as
   a required reviewer, so an upload needs a click to go out.

If either name does not match exactly (workflow file name, environment name,
owner or repository), PyPI rejects the upload with an "invalid-publisher"
error and nothing is published.
