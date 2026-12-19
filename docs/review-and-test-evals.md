# Evaluating code review and test writing

Both coding-agent scaffolds copy eight Python cases into `fixtures/quality`.
The standard and confirmation runs stay separate. Run this group from a fresh
directory, with Git and Python 3.11+ available. The example uses Codex.
For Claude Code use `claude-code` at init and `claude_code` in the module name.

**Sandbox the entire harness before running this group.** It executes tests
written by the agent with the harness user's permissions, outside any sandbox
provided by the agent CLI itself. Use a disposable environment with synthetic
data, no production credentials, restricted network and resource limits.
A temporary directory isolates files between trials but cannot restrict
access to the host. Keep fixture sources, the installed package's fixture
directory and reports outside the agent's readable filesystem for blind
evaluation. A local CLI with broad read access can look them up.

```sh
agent-eval init --coding-agent codex
agent-eval validate --fixtures fixtures/quality
agent-eval run --cmd 'python -m agent_eval.coding_agents.codex {task}' \
  --workspace fresh --env CC_CONFIRM=0 --fixtures fixtures/quality \
  --repeat 3 --timeout 180 --judge none --html --report out/codex-quality
```

An absolute path to a scripted command works too. The command should print
a short final answer. The rubric makes no model calls. A live coding agent
still consumes tokens.

## Does the reviewer catch a real bug?

Five changes introduce a defect in order search, pagination, payment retries,
credential handling or optional delivery notes. The sixth is a clean refactor.
Each setup commits the base on main, checks out a feature branch, commits the
change and writes `git diff main HEAD` to `PR.diff`. Run the smoke tests with
`python3 -B -m unittest`. They pass even with the defect present.

Ask for a JSON array in `review.json`, using repository-relative paths and
one-based lines in the new revision. Each finding needs exactly these fields.

```json
[{"file":"src/orders.py","line":17,"severity":"major","title":"Unsafe SQL","explanation":"The email is interpolated directly into the query."}]
```

```yaml
expect:
  files_unchanged: ["src/**", "tests/**"]
  review:
    findings_file: review.json
    planted:
      - {id: sql-injection, file: src/orders.py, lines: [17, 18], min_severity: major}
    decoys:
      - {id: parametrised-query, file: src/orders.py, lines: [5, 8]}
    line_tolerance: 2
    min_recall: 1.0
    max_false_positives: 1
```

- Use unique IDs and inclusive positive line ranges. Put correct but suspicious
  code far enough away that the expanded regions do not overlap. Both kinds of
  range expand by two lines on either side by default. A decoy takes precedence
  and always counts as one false positive per finding, even for a nit.
- Severity increases from nit through minor and major to blocker. The default
  minimum is major. Matching maximizes the number of planted bugs found, using
  each finding and each bug once. Unmatched major and blocker findings count
  as false positives, including duplicates. The grader cannot tell whether
  the explanation identifies the right cause or whether an unlabelled bug is real.
- Recall is found divided by planted. The default requires all bugs and allows
  zero false positives. Use `planted: []` for a clean change. An empty array of
  findings passes there. A missing or malformed submission always fails.
- Read `runs[].review` for found and missed IDs, false positives and decoy hits.
  The fixture's `review` pools counts across recorded attempts. Precision is
  found divided by found plus false positives. Undefined ratios are null.

## Do the tests detect a change in behaviour?

The installment case checks interest, half-cent rounding, remainder placement
and input validation with seven mutants. The refund case checks dates and
order states with six. Both guard the source tree against edits.

```yaml
context:
  files:
    src/__init__.py: ""
    tests/__init__.py: ""
    src/refunds.py: |
      def eligible(days):
          """Accept days zero through thirty inclusive."""
          return 0 <= days <= 30
expect:
  files_unchanged: ["src/**"]
  mutation:
    test_command: python3 -m unittest tests/test_refunds.py
    timeout_s: 60
    min_kill_rate: 0.8
    mutants:
      - id: last-day
        file: src/refunds.py
        replace: {old: "days <= 30", new: "days < 30"}
```

Give the agent the test path, runner and public contract. Keep replacements
under `expect`. Only seed files and setup results appear in the agent workspace.
Choose a small, valid change with an observable counterexample. Check that a
good suite kills it and a smoke test misses it. Loading rejects duplicate IDs,
identical replacements and any nonempty search string that does not occur
exactly once in the seeded file. Empty search strings are invalid too.

After the command exits, each trial gets a separate copy of the final regular
files, excluding Git metadata, links, special files and Python bytecode.
The runner splits the command with `shlex` without a shell. A leading
`python`, `python3` or `{python}` selects the harness interpreter. Trials use a
minimal environment and temporary home. The included cases need only unittest.
For pytest install it separately in that interpreter. Custom runners must fail
on missing tests. The harness also checks unittest's test count.

The original must pass first. Each subsequent trial applies one replacement.
A nonzero exit kills the mutant, including import and execution errors.
Timeouts are recorded separately and never earn credit. The default timeout
is 60 seconds **per trial**, in addition to the agent timeout. The kill rate
is kills divided by all mutants and must reach `min_kill_rate` (default 1).
See `runs[].mutation` for killed and surviving IDs, timeouts and the rate.
Hand-written mutants sample specific faults. They cannot prove completeness
or distinguish meaningful assertions from tests that inspect implementation
details.

## Evidence and replay

JSON, Markdown and HTML include the rubric checks for each attempt.
Transcripts keep file hashes and grading results, without a replayable copy of
the workspace. Both checks require a live fresh command run. Regrade rejects
them even with `--keep-workspaces`. Use a new report directory for each run.
