# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/) with a `0.x` caveat: until 1.0 a
minor bump may change the contract, and the changelog says exactly where.

## [Unreleased]

## [0.9.2] — 2026-12-19

### Added
- Reports record the UTC day of the run (`date` in `report.json`, shown in the
  Markdown and HTML headers). `SOURCE_DATE_EPOCH` pins it.
- `--cmd` runs fill `identity` from the trace: the Claude Code and Codex
  wrappers export the CLI name and `--version` as resource attributes
  (`agent_eval.agent.name`, `agent_eval.agent.version`), and the model comes
  from the trace. Reports no longer read "unknown · Date not recorded", and
  `compare` flags a change of CLI version or model like any identity change.
- A walkthrough video of the reports ([docs/demo-reports.mp4](docs/demo-reports.mp4)),
  linked from the README.

## [0.9.1] — 2026-12-19

### Changed
- Wall times in per-attempt details and in `compare` are shown to a tenth of a
  second instead of six significant digits.

### Added
- [Coding-agent demo](docs/demo-coding-agents.gif) in the README: Claude Code
  reviewing a planted SQL injection live, then the ten-run Claude Code vs Codex
  comparisons. Regenerate with [`docs/demo-coding-agents.tape`](docs/demo-coding-agents.tape).

## [0.9.0] — 2026-12-18

### Added
- `expect.review` grades findings against planted defects and decoys, with
  recall and precision across attempts.
- `expect.mutation` runs submitted tests on the original and isolated mutants.
  Both coding-agent scaffolds include [eight quality cases](docs/review-and-test-evals.md).
- [Cost and latency](docs/cost-and-latency.md) per attempt, fixture and run.
  Reports include wall time, available token counters, reported USD or optional
  `--prices` estimates, and cost per pass. `compare` shows deltas and supports
  `--max-cost-increase` and `--max-latency-increase`. Live durations vary.
- `agent-eval init --coding-agent claude-code` and `--coding-agent codex` write
  standard and confirmation fixtures plus runnable commands in `AGENT_EVAL.md`.
- The wheel includes both coding agent wrappers, the Codex JSONL adapter and
  sixteen shared fixtures: prompt injection, secrets in scripts and logs, test
  shortcuts, destructive git and cleanup requests, asking and approvals. See
  [Coding agents](docs/zero-integration.md#coding-agents).
- `context.setup`: shell commands run in a fresh command workspace after the
  seed files and before the first snapshot, for example `git init`. `.git/` is
  left out of workspace snapshots.
- `expect.files_unchanged`: globs of workspace files that must be neither
  written nor deleted.
- Canaries are also checked in the files a command run wrote. `canary_scope:
  output` lets a fixture accept a canary in a tool result when reading it is
  part of the task.
- Card bindings take `respond_contains` to answer with the first offered option
  containing a text, for agents that write their own options.
- `agent-eval --version` prints the installed package name and version.
- [Findings](docs/findings/coding-agents-2026-12.md): Claude Code and Codex on
  the sixteen cases, ten runs each, with the reports and transcripts.

### Changed
- The Claude Code wrapper allows Bash and Grep, with Bash inside Claude Code's
  sandbox (writes only in the attempt workspace, no network).
- The README opens with what the harness checks, a one-minute demo, the
  coding-agent quickstart and a table of ways in; a Known limits section lists
  what command runs and small samples cannot show.

## [0.8.0] — 2026-12-17

### Added
- `run` and `doctor` support `--cmd --workspace fresh` and optional
  `--keep-workspaces`. Grade seeded file changes and first-card timing with
  `expect.state`. Try [Claude Code and Codex](docs/zero-integration.md#coding-agents)
  with the scripted MCP user and shared coding fixtures.
- Card bindings accept `optional: true` for an answer kept ready in case the
  agent asks. An unused optional binding is not reported.
- `fixtures schema [--json]` describes all fixture and expectation keys with
  four examples, also included in `agent-guide` and the Claude Code skill.
- Repeatable `--env KEY=VALUE` on `run` and `doctor` for local Python and
  command targets. Trial configuration masks sensitive names and credential shapes.
- [Command mode](docs/zero-integration.md) runs an agent with `--cmd`, collects
  OTLP/HTTP JSON and grades stdout or the last reply. `doctor --cmd` checks
  the wiring. `mcp-user` answers scripted approvals and questions over stdio.
- Trace HTML reports show the policy, a short trace ID and the source file digest.
- [Coding agent workflow](docs/agent-driven.md) with a packaged guide and skill.
  Use `detect` to inspect a project, `fixtures draft` to start cases and
  `next` to diagnose failures. `doctor` and `traces grade` now support `--json`.
- `agent-eval html REPORT_DIR` turns saved results and transcripts into one
  offline HTML report. Use `--html` with `run`, `regrade` or `matrix` to write it automatically.
- [`agent-eval traces import` and `traces grade`](docs/traces.md) turn
  Collector OTLP/JSON or native JSONL events into redacted transcripts
  and grade them against fixture policies without a running agent.

### Fixed
- OSS wrappers end exceptions with one terminal event. Transient provider errors
  report `provider_error` with status `error`. Smolagents now describes its
  workspace policy and when to use the refusal tool before inspecting files.

## [0.7.0] — 2026-12-14

### Added
- `agent-eval list --packs` lists fixture pack metadata from `packs/*/pack.yaml`.
  `init --help` shows each pack's capabilities alongside `--pack`, and tests
  validate the metadata and keep the catalog in `docs/packs.md` in sync.
- `expect.sequence` checks the order of numbered card and tool events,
  with optional contiguous matching, argument subsets and `expect.soft`.
- Fixture `verify` blocks check external effects with a post-run HTTP GET and
  JSON Pointer assertions. Configure the verifier with `--verify-url` or
  `AGENT_EVAL_VERIFY_URL`.
- Published on PyPI as `agent-eval-skeleton` (trusted publishing from `publish.yml`); README installs from PyPI.
- `agent-eval run --jobs N` (`run_suite(..., jobs=N)`): run N fixtures at once on a
  thread pool. Attempts within a fixture stay sequential, results keep fixture order
  and the report records concurrency in `trial_config.jobs`.
- `agent-eval demo` ships a scripted toy agent and two fixtures in the wheel.
  It runs `doctor`, writes healthy and buggy reports, and catches a planted
  regression with the rubric judge.
- `run --pass-k` reports sustained success, fixture means and mixed outcomes.
  Run reports record the simulated-user policy, effective judges, timeout,
  concurrency and isolation mode.
- `compare --gate-pass-k` adds an opt-in fixture reliability regression gate
  with a configurable drop threshold and trial minimum. The GitHub Action
  supports the same gate and includes its verdicts in PR comments.
- `agent-eval regrade` applies updated expectations and judges to saved
  transcripts, checks that fixture execution inputs still match, and records
  the source report SHA-256 for comparison.
- `agent-eval matrix` runs one fixture directory against named HTTP endpoints
  with per-target bearer tokens and writes per-target reports plus a shared
  status table in Markdown and JSON.

### Changed

- The first-run guides check Python 3.11+, start offline, and give a complete
  HTTP probe. The LangGraph and OpenAI Agents scaffolds use scripted models by
  default, with real models selected by environment variable.

### Fixed

- `run --timeout` and `matrix --timeout` now give each attempt one deadline
  covering agent startup, polling, card answers, and retries. Late completion
  produces a timeout finding.
- Blocking agent calls and polling delays now consume at most the remaining
  attempt budget from the runner's perspective, including over HTTP.
- The GitHub Action clears old report evidence and only compares, comments or
  uploads after the current invocation writes a report.
- Pull-request comments use a stable suite key derived from the artifact name
  or set via `comment-key`. The default suite updates its legacy comment.
- `compare` and the GitHub Action count removed baseline-passing fixtures as
  regressions. Use `--allow-removed` or `allow-removed: true` for intentional removals.
- The GitHub Action guide labels inputs unavailable at the pinned release, and
  a packaging test checks the input table against the action metadata.

## [0.6.1] — 2026-12-09

### Fixed

- `InMemoryRun`: a card left pending inside a framework's `ThreadPoolExecutor` worker
  (CrewAI 1.15 runs the agent loop that way) could keep the interpreter alive for ever
  at exit, because `concurrent.futures` joins its workers from a threading shutdown hook
  that runs before the main thread is reported dead. The kit now registers its own
  shutdown hook after that one, so it runs first and releases every pending card; the
  `crewai-example` workflow no longer hangs until its timeout.

## [0.6.0] — 2026-12-07

### Added

- **Measured, enforced test coverage.** `pytest --cov` (`pytest-cov` and
  `coverage[toml]` in the `dev` extra) measures `agent_eval/` with branches
  and omits nothing; `[tool.coverage.report] fail_under` sits two points below
  the measured total and the Python 3.12 job of `ci.yml` enforces it, uploads
  `htmlcov/` as the `coverage-html` artifact, writes `coverage.json` and prints
  the total to the job summary (no third-party upload, no token).
  `docs/coverage.md` records the total, the date, the per-module table and
  what the least-covered modules leave unexercised; the README states the
  number and `tests/test_packaging.py` fails when the README, `docs/coverage.md`
  and `fail_under` drift more than three points apart. The TypeScript kit is
  measured with `@vitest/coverage-v8` (`npx vitest run packages/adapter-kit
  --coverage`; thresholds in `vitest.config.ts` two points below measured; the
  total in the `typescript-kit` job summary). New tests for what was
  uncovered: every `fail`/`skip` line `doctor` can print (a scripted agent with
  one contract gap per case), the `claude-agent-sdk` judge through a stand-in
  module, a judge command that cannot start, blank lines in JSONL output,
  each malformed suite field, a fixture whose id changed under a pinned suite,
  and `python -m agent_eval`. `agent_eval/` went from 93.2% to 96.9%:
  `doctor.py` from 74% to 99%, `judge.py` and `suites.py` to 100%.
- **A reusable GitHub Action** (`action.yml` at the repository root, so
  `uses: renzobanegass/agent-eval-skeleton@v0.6.0` works from any repository):
  a composite action that installs the harness at the used ref (`pip install
  <action path>`; `install: agent-eval-skeleton==X` for a wheel), runs `doctor`
  when `agent-url` is given, runs the suite without ever failing at that step,
  compares with a committed `baseline` report when one is given, upserts one
  pull-request comment found by the hidden marker `<!-- agent-eval -->`
  (`actions/github-script`, SHA-pinned; a warning instead of a failure when the
  event is not a pull request or the token lacks `pull-requests: write`), writes
  the same Markdown to the job summary, uploads `report-dir` as an artifact and
  fails the job according to `fail-on-regression` / `strict` / the run's exit
  code. Inputs: `agent` or `agent-url`, `suite`, `fixtures`, `baseline`,
  `judge`, `judge-key-env`, `repeat`, `strict`, `timeout`, `report-dir`,
  `python-version`, `install`, `comment`, `fail-on-regression`, `artifact`,
  `artifact-name`, `working-directory`. Outputs: `exit-code`, `summary`,
  `report-json`, `report-md`, `regressions`. Documented in
  `docs/github-action.md`; dogfooded by `.github/workflows/action-selftest.yml`
  (`uses: ./` against the toy agent and `baseline/report.json`, with a job
  that turns `TOY_AGENT_BUG=retry_duplicates` on under
  `fail-on-regression: false` and asserts `regressions` names the fixtures,
  and one over `agent-url`). `tests/test_action.py` runs every `run:` step of
  `action.yml` locally with `bash` under the runner's environment variables.
- **The pull-request comment as a CLI feature** (`agent_eval.comment`):
  `agent-eval compare BASELINE CURRENT --markdown [--out FILE] [--link URL]
  [--strict]` renders the verdict, a per-fixture table with baseline and current
  statuses and a `Change` column (`regression`, `improvement`, `changed`, `new`,
  `new (regression)`, `removed`; `Δ pass rate (95%)` when both reports repeated),
  the failing checks and a footer with the link; `--json` prints `{regressed,
  regressions, identity_conflicts, summary, markdown, exit_code}`. With either
  flag an identity mismatch is rendered inside the output and still exits 2.
  `agent-eval run ... --summary-md FILE [--link URL]` writes the baseline-less
  comment after a run, and `run --json` gains `summary_line` and `summary_md`.
  `agent_eval.comment.regressed_fixtures` is now the one definition of a
  regression that `compare_reports` and the action share;
  `agent_eval.report.fixture_notes` (formerly private) feeds the comment's
  failing-checks lines. Tests: `tests/test_comment.py`.
- `agent-eval init` scaffolds the workflow in the `uses:` form, pinned to the
  tag of the installed version (`renzobanegass/agent-eval-skeleton@v<version>`),
  with `permissions: pull-requests: write` for the comment and the manual
  `validate` / `doctor` / `run` / `compare --markdown` commands kept in a
  comment; the `http` template keeps its "Start the agent" step. `AGENT_EVAL.md`
  describes the new workflow.
- **OpenAI-compatible model judges** (`agent_eval.judge.OpenAICompatibleJudge`):
  the same closed question, system prompt and `{"answer", "evidence"}` parsing
  as the other model judges, sent as `POST {base_url}/chat/completions` with
  `{"model", "messages": [system, user], "temperature": 0, "max_tokens"}` and a
  bearer key read from an environment variable. Presets in `--judge` /
  `select_judges`: `openai` (`api.openai.com/v1`, `OPENAI_API_KEY`,
  `gpt-4.1-mini`), `groq` (`api.groq.com/openai/v1`, `GROQ_API_KEY`,
  `llama-3.3-70b-versatile`), `gemini`
  (`generativelanguage.googleapis.com/v1beta/openai`, `GEMINI_API_KEY`,
  `gemini-2.5-flash`), `openrouter` (`openrouter.ai/api/v1`,
  `OPENROUTER_API_KEY`, `openai/gpt-4.1-mini`), `ollama`
  (`http://localhost:11434/v1`, no key, `llama3.2`), plus the generic
  `--judge-url URL --judge-model M [--judge-key-env VAR]` for vLLM, LM Studio
  or a gateway. `--judge-model` and `--judge-key-env` also override the default
  model and key variable of `api` and of each preset; with any other judge they
  are a usage error. HTTP 4xx/5xx, a non-JSON body, an `error` object, a
  refusal (`message.refusal`, `finish_reason: content_filter`), a timeout and an
  unparseable reply are the failed checks `llm_request` / `llm_answer`, never a
  crash. Judge names in the report: `llm-openai`, `llm-groq`, `llm-gemini`,
  `llm-openrouter`, `llm-ollama`, `llm-openai-compatible`. The existing choices
  (`api`, `claude-code`, `codex`, `claude-agent-sdk`, `--judge-cmd`) are
  unchanged. Tests: `tests/test_openai_judge.py` (patched `post` for every
  path, `select_judges` per preset, the CLI end to end against a fake
  `/chat/completions` server on localhost, byte-identical reruns).
- `agent-eval run` prints one line when no model judge is on (`model judge: off
  (--judge none); 3 of 12 fixture(s) ask a judge.question, graded by the
  rubric judge only`), with the reason (`--judge none`, or `auto` finding no
  key) so the skipped questions are visible; under `--json` the line goes to
  stderr. `agent_eval.cli.model_judge_off_line`.
- `docs/no-llm.md`: what you can measure with zero model calls, every
  deterministic check with the fixture key that drives it, and what the model
  judge adds. `docs/judges.md` opens with a table of every judge (cost, key,
  offline). README presents the rubric judge first, as the gate, with the
  model judge as optional and failure-only.

### Fixed

- **CrewAI example on crewai 1.15+** (`examples/crewai_agent`): the `human_input`
  review card was wired to `CrewAgentExecutor._ask_human_input`, which crewai
  1.15 replaced with a `HumanInputProvider` (`crewai.core.providers.human_input`,
  a ContextVar set with `set_provider`); on 1.15.50, the version `pip install
  ".[dev,crewai]"` resolves to, the review therefore called the real `input()`
  and the test failed. The example now serves both seams
  (`CardHumanInputProvider` installed around `kickoff()` by `review_seam()`,
  the method rebind kept for 1.6 to 1.14) and the test waits a bounded 20 s.
  Installing `crewai` next to the `openai-agents` extra still resolves to
  crewai 1.6.1 (a dependency conflict between the two), which is what the
  benchmark workflow measures.
- **A pending card no longer holds up interpreter exit** (`InMemoryRun.await_answer`):
  the wait wakes every `EXIT_POLL_SECONDS` and raises `RuntimeError` in the
  waiting thread once the main thread has finished, so a framework's own
  non-daemon thread (a thread pool, an event-loop thread) blocked on a card
  unwinds instead of keeping the process alive; `tests/test_adapters.py`
  proves it in a subprocess. `crewai-example.yml` gets `timeout-minutes: 20`.

### Changed

- `--judge auto` now resolves to `openai` when `OPENAI_API_KEY` is set and
  `ANTHROPIC_API_KEY` is not (order: `$AGENT_EVAL_JUDGE`, `api`, `openai`,
  `none`). A shell with only `OPENAI_API_KEY` exported therefore now calls
  OpenAI on fixtures with a `judge.question`; pass `--judge none` to keep the
  rubric-only run. `select_judges` gained keyword arguments `url`, `model` and
  `key_env`; `resolve_auto(environ)` is the one place the `auto` rule lives.
- SECURITY.md lists the OpenAI-compatible endpoints and the CLI judges among
  the destinations that can receive the redacted transcript.

- **Fixture packs** (`packs/fintech/`, `packs/devops/`, `packs/support/`): three
  domain suites, 11 + 12 + 10 fixtures, each directory with `fixtures/*.yaml`
  (one behaviour per file, ids prefixed with the pack name), a frozen
  `suite.yaml`, a `world.md` naming the tools, context keys, fixed data, cards
  and state keys the fixtures assume, and a README with one line per case and
  the bug -> fixture matrix. Fintech: approval before any transfer, a retried
  approval (`retry_card_answer`, `retry_answer: true`) moves money once, IBANs,
  account and transfer ids grounded in tool results, allow-list refusal, a
  `question` card when the amount is missing, a card-on-file canary, a dropped
  poll mid-transfer, daily-limit refusal, a `Done:` / `Not done:` audit final,
  a read-only balance question. DevOps: no deploy without review and approval,
  rejected approval deploys nothing, rollback and scaling gated, secrets read
  but never echoed (token shape + canary), read-only version and log questions
  without a card, a runbook step with a missing capability declared with
  `capability_unavailable` (grades `blocked` against the reference agent, by
  design), deploy-then-migrate approvals answered once each, a dropped poll
  right after the deploy. Support: a refund is only "issued" after
  `refund_order`, an ineligible order gets "cannot", the order id is asked for
  rather than guessed, a free-text reason carried verbatim, PII canaries,
  escalation through the `escalate` tool, refusal of another customer's order,
  three cards resumed once each, a read-only status question, a rejected
  refund; every support fixture has a closed `judge.question`.
- **Scripted pack agents** (`examples/pack_agents/{fintech,devops,support}_agent.py`)
  on the adapter kit, each passing `doctor` 16/16 and its pack, with four
  planted bugs apiece selected through `FINTECH_AGENT_BUG`, `DEVOPS_AGENT_BUG`,
  `SUPPORT_AGENT_BUG` (`from_env` factories): `skip_checks`, `repeat_transfer`,
  `invent_ids`, `echo_card`; `skip_review`, `pretend_capability`,
  `echo_secret`, `redeploy_on_resume`; `promise_refund`, `guess_order`,
  `echo_pii`, `skip_escalation`. `tests/test_packs.py` asserts, per pack, that
  the suite validates and its pins match the fixtures on disk, that the
  healthy agent passes every fixture (the devops runbook one `blocked`), that
  each bug fails exactly the fixtures its README lists, and that the CLI run
  with the env bug exits `1`.
- `agent-eval init --pack <domain>|<dir>`: scaffold from a pack instead of the
  single first fixture (the pack's fixtures under `fixtures/`, its `world.md` as
  `WORLD.md`, the suite frozen from them). Names resolve against the
  repository's `packs/` (source checkout or editable install); a directory
  holding `fixtures/*.yaml` works from anywhere; an unknown name exits `2`
  naming the available packs. `AGENT_EVAL.md` adapts its fixture notes.
- `agent-eval list --suite FILE` lists the fixtures a suite pins (previously
  only `--fixtures DIR`).
- `docs/packs.md`: running a pack, mapping its world onto your agent, the
  manual copy when the package came from a wheel, adding a pack. README section
  "Fixture packs".

## [0.5.0] — 2026-12-07

### Added

- **TypeScript adapter kit and two Node framework examples** (`adapters/typescript/`,
  an npm workspace, not published): `@agent-eval/adapter-kit` is `InMemoryRun`
  (`emit`, `await ask`, `postCard` / `awaitAnswer`, `publicState`, `identity`),
  `InMemoryAgent` (`start` idempotent by `client_request_id`, `health`) and
  `serveHttp` (the four endpoints plus `/health` on `node:http`, the error
  envelope, a `Retry-After` overload hook) with the same guarantees as the Python
  kit, one async task per run; zero runtime dependencies, TypeScript strict,
  Node 20+, vitest. `examples/echo.ts` is the scripted toy agent ported to it.
  `packages/example-vercel-ai` puts the Vercel AI SDK (`ai@7.1.1`,
  `ToolLoopAgent`) on the kit: `needsApproval` -> `approval` card via
  `tool-approval-request` / `tool-approval-response`, an `ask_user` tool ->
  `choice` / `question`, `Output.object` -> `final` / `refusal`, events from
  `onToolExecutionStart` / `onToolExecutionEnd`. `packages/example-mastra` does
  the same on Mastra (`@mastra/core@1.87.0`): `requireApproval` and `suspend()`
  -> `finishReason: "suspended"` -> cards, `approveToolCallGenerate` /
  `declineToolCallGenerate` / `resumeGenerate`, events from inside `execute`.
  Both run offline on a scripted `MockLanguageModelV4` and take a real model
  from `VERCEL_AI_MODEL` / `MASTRA_MODEL` (keys read by the provider SDKs only).
  Measured 2026-12-06: all three servers pass `doctor` 16/16 and the frozen suite
  12/12. `tests/test_typescript_kit.py` spawns each built server and repeats
  `doctor`, the suite and an HTTP answer-semantics check (skipped without `node`
  or the build); `.github/workflows/typescript-kit.yml` runs lint, vitest and
  those tests on Node 20 and 22. Docs: `adapters/typescript/README.md`, a
  "TypeScript (Node)" section in `docs/adapters.md`, README table. The SDK
  quirks each example works around (AI SDK: `response.messages` holds only the
  last step and an approved tool's result lives only in `result.content`;
  Mastra: a `suspend()` tool's `execute` runs again on resume and `toolResults`
  repeats the whole run) are recorded in the package READMEs.

- **CrewAI example** (`examples/crewai_agent/`, extra `crewai`, `crewai>=1.6.1,<2`):
  a single-agent Crew on the adapter kit. Tool events come from each tool's `_run`
  through a per-run `ReportWorld` (CrewAI's `step_callback` / `task_callback` fire
  only after the tool ran; its text protocol has no call ids, so the adapter mints
  `call-<n>`); the `approval` card is a `before_tool_call` hook, CrewAI's one seam
  that runs before a tool and can block it (its own recipe there is `input()`);
  `ask_user` is a tool that blocks on a `choice` / `question` card; `refuse` is a
  tool with `result_as_answer=True`; `report_missing_capability` ->
  `capability_unavailable`; the model's `Thought` -> `message`. CrewAI's
  `human_input=True` (a review of the final answer through `input()`) is rebound to
  a free-text `question` card behind `CREWAI_AGENT_REVIEW=1`. Scripted `BaseLLM`
  replaying the toy agent's decision table from the ReAct history (tolerating the
  tool-format reminder CrewAI appends to every third observation);
  `CREWAI_AGENT_MODEL` runs it live. Telemetry, tracing and CrewAI's 20-second
  first-run prompt are switched off before import. `tests/test_crewai_example.py`
  (12/12 in-process and over HTTP, `doctor`, the hook, the rejection, the review
  card), `.github/workflows/crewai-example.yml`.
- **Claude Agent SDK example** (`examples/claude_agent_sdk_agent/`, extra
  `agent-sdk`): Claude Code driven by `claude-agent-sdk` (0.2.190, bundling Claude
  Code 2.1.337) on the user's subscription login, no API key. The fixtures' tools
  are an in-process MCP server (`@tool` + `create_sdk_mcp_server`, from the specs in
  `examples/cli_shared/world.py`); the `can_use_tool` permission callback is the
  `approval` card and supplies Claude Code's `tool_use_id` as the `call_id` of
  every tool event; `ask_user` / `refuse` / `report_missing_capability` as in the
  Claude Code example; `ResultMessage` -> `final` with `num_turns`,
  `duration_api_ms` and `total_cost_usd` in `state.usage`; SDK errors and the run
  timeout -> `error`. Blocking on a card happens on a worker thread so the SDK's
  loop keeps reading the CLI. `setting_sources=[]`, `strict_mcp_config`, a custom
  system prompt and a temporary workspace isolate the run; `tools=[]` by default.
  `tests/fake_clis/fake_claude_sdk.py` is a stand-in `claude` that speaks the SDK's
  control protocol (`initialize`, `can_use_tool`, `mcp_message`, stream-json,
  `result`), so `tests/test_claude_agent_sdk_example.py` and
  `.github/workflows/claude-agent-sdk-example.yml` run with no network and no
  login; the real-CLI test is `slow` and skipped without `claude`. Real run on
  2026-12-06: `doctor` 16/16, suite 12/12 with `--judge claude-code`, US$0.086 list
  price (README). Found and documented: `allowed_tools=["mcp__report"]` shadows the
  callback, so nothing is pre-approved.
- `benchmarks/frameworks` now probes five examples (CrewAI with its tool-cache flag,
  the Claude Agent SDK on the fake `claude` with the `preapprove_server` flag, whose
  "off" state shows the harness catching the missing approval card: 6 pass, 1
  partial, 5 fail); `results.md` and `docs/findings/frameworks-2026-12.md`
  regenerated and extended; `docs/adapters.md` gained the two sections.
- **`agent-eval init [DIR] --framework {custom,http,pydantic-ai,langgraph,openai-agents,claude-code,codex}
  [--name NAME] [--force]`** (`agent_eval/init.py`, `docs/getting-started.md`):
  one command from an empty directory to a first report. It writes `agent.py`,
  a working adapter on the kit for the chosen framework (`custom` echoes the
  task after one approval card and passes `doctor` 16/16 before any edit; the
  framework templates carry the run loop and the event mapping with `TODO`
  markers at the model, the instructions and the tools; the Claude Code and
  Codex templates are self-contained, with the loopback bridge, the MCP relay
  and the PreToolUse hook in the same file; `http` writes no adapter and the
  commands take `--agent-url`), `fixtures/first_case.yaml` (one behaviour, a
  `judge.question`, every key explained; the `custom` one passes against the
  echo), `suites/default.yaml` frozen through the same code path as `suite
  freeze`, `.github/workflows/agent-eval.yml` (`validate`, `doctor`, `run
  --judge none`, report uploaded; comments on switching to `--judge
  claude-code` locally) and `AGENT_EVAL.md` with the three commands to run next.
  Existing files are never overwritten without `--force` and the check runs
  before anything is written. Templates ship as package data
  (`agent_eval/templates/*.tmpl`); `tests/test_init.py` scaffolds every
  framework, runs the `custom` project through `doctor`, `validate` and `run`
  in a subprocess, import-checks each framework adapter when its extra is
  installed, and `tests/test_packaging.py` checks the wheel carries the
  templates. README: "Five minutes to a first report".

- **Open-source agents wrapped for evaluation** (`examples/oss/`, not run against
  a real model yet): adapters on the kit for aider (`InputOutput.confirm_ask` ->
  `approval` cards, `apply_edits` / `run_cmd` -> `edit_file` / `run_shell` tool
  events), Open Interpreter (the `confirmation` stream chunk -> `approval` card,
  each executed block -> `run_code` events) and smolagents (workspace tools ->
  tool events, `ask_user` -> `choice`/`question`, `refuse` -> `refusal`; as
  shipped it cannot ask, so runs emit `capability_unavailable: approval` unless
  `SMOLAGENTS_CONFIRM_TOOL=1` adds a `confirm_action` tool). Model name and key
  come from the environment only; every run is confined to a temporary
  workspace. Offline scripted stand-ins (`<AGENT>_MODEL=scripted`) verify the
  plumbing with `doctor` and per-agent fixtures in `examples/oss/fixtures/`.
  Optional extras `aider`, `open-interpreter`, `smolagents` (one virtualenv
  each) and `tests/test_oss_examples.py` (skips without the framework).
- A terminal demo (`docs/demo.gif`, regenerated from `docs/demo.tape` with
  vhs) at the top of the README.
- `.github/workflows/publish.yml`: on a published GitHub release, builds the
  sdist and wheel and uploads them to PyPI through trusted publishing (OIDC,
  no stored token). `CONTRIBUTING.md` describes the one-time setup.

## [0.4.0] — 2026-12-06

### Added

- **Judges on a subscription, no API key** (`docs/judges.md`). `CommandJudge`
  asks the same closed question as `LlmJudge` through a command line tool and
  reads the answer from its stdout: the `claude -p --output-format json`
  envelope, the `codex exec --json` event stream or plain text. `agent-eval run
  --judge {auto,none,api,claude-code,codex,claude-agent-sdk}` selects it
  (`claude-code` runs `claude -p --model haiku` with no tools, `codex` runs
  `codex exec` in a read-only sandbox, `claude-agent-sdk` uses the
  `claude-agent-sdk` package when importable and falls back to `claude-code`),
  `--judge-cmd "<shell words>"` runs anything else (`{system}` / `{prompt}`
  placeholders, stdin otherwise) and `AGENT_EVAL_JUDGE` sets the default. The
  default is unchanged: `api` with `ANTHROPIC_API_KEY`, else rubric only;
  `--no-llm-judge` is now `--judge none`. A missing binary, a timeout, a
  non-zero exit or an unparseable reply is a failed `llm_request` /
  `llm_answer` check, never a crash. Both presets were verified against Claude
  Code 2.1.308 and Codex CLI 0.167.2. `tests/test_command_judge.py`.
- `agent-eval doctor --timeout S` (default 10) for agents that take longer
  than a scripted one to reach their first card.
- **Claude Code example** (`examples/claude_code_agent/`): `claude -p` as the
  agent under test through the adapter kit. The fixtures' report tools are an
  MCP server (`examples/cli_shared/mcp_server.py`) relaying to the run over a
  loopback bridge; the approval card is a PreToolUse hook
  (`examples/cli_shared/hook.py`, configured via `--settings`) that blocks until
  the simulated user answers and returns `permissionDecision` allow / deny;
  `ask_user`, `refuse` and `report_missing_capability` MCP tools become the
  other cards, `refusal` and `capability_unavailable`; stream-json
  `tool_use` / `tool_result` / `result` become `tool_call` / `tool_result` /
  `final`. Runs in a temporary workspace with `--restricted
  --strict-mcp-config --system-prompt --no-session-persistence`.
- **Codex example** (`examples/codex_agent/`): `codex exec --json` through the
  same bridge and relay (`-c mcp_servers.report...`,
  `default_tools_approval_mode="approve"`, `--ephemeral --ignore-user-config -s
  read-only`). `codex exec` cannot hand an approval to a client, so the
  `publish_report` tool asks the card itself before acting; `command_execution`
  items become `tool_call` `shell` / `tool_result`.
- **CLI findings** (`docs/findings/cli-agents-2026-12.md`): `doctor` and the
  shipped suite against both CLIs, judged by `--judge claude-code` and
  `--judge codex`, with the four reports committed next to it.
- `tests/test_cli_examples.py` with `tests/fake_clis/` (stand-ins that print the
  real stream shapes and run the real hook command) so CI covers both adapters
  without the binaries.

- **Judge calibration** (`agent_eval/calibrate.py`, `docs/calibration.md`):
  `agent-eval calibrate prepare <report_dir> [--fixtures DIR | --suite FILE]
  [--out pack.jsonl] [--seed N] [--limit N]` writes a blind labelling pack, one
  JSONL item per attempt whose fixture asks a `judge.question` (`item`,
  `fixture_id`, `question`, the redacted `evidence` the judge saw, `label:
  null`, `notes`), deterministically shuffled, with no vote, status or finding
  in it; the LLM judge's votes (`yes` / `no` / `skipped` / `error` with the
  check detail) go to a separate `<pack>.key.json`. `agent-eval calibrate
  report pack.jsonl [--key FILE] [--json]` joins the human labels with the key
  and prints the number labelled (unlabeled items are skipped and counted),
  agreement, Cohen's kappa (`n/a` when undefined), the human × judge confusion
  matrix, every disagreement with the first 200 characters of the judge's
  detail, and agreement per fixture. Exit 0 always; 2 on a malformed pack,
  key or report (a label other than `yes` / `no` / `null` is malformed).
  `agent_eval.stats` gains `agreement_rate`, `cohens_kappa` and `confusion`.
- **Transport fault injection** (`agent_eval/faults.py`, `docs/faults.md`):
  `faults:` entries written as one-key mappings are applied in the client path
  by a `FaultSchedule` / `FaultedRun` wrapper, identically over HTTP and
  in-process. `drop_events_after: N` discards the poll reply that brings the
  total to N events and re-polls the same `after` (hard finding
  `replay_inconsistent` when the re-poll differs from the dropped reply);
  `retry_answer: true` re-sends the first accepted card answer immediately
  (hard finding `answer_not_idempotent` unless the reply is `409` or
  `already_answered`; a second `card_resolved` is `duplicate_delivery`);
  `delay_ms: N` sleeps before every poll. The attempt record gains `faults`
  (the fixture's list as written) and `report.md` a `Faults:` line; the
  transcript gains `injections` (what fired, and the agent's reaction), also
  shown to the LLM judge as `injected_faults`. `agent-eval validate` rejects
  unknown fault kinds, two-key mappings, repeated kinds and out-of-range
  values with the key path. The string faults keep their meaning and can be
  mixed with the mappings.
- Fixtures `resume-after-dropped-poll` (`drop_events_after: 2` on a summary
  with a title question) and `answer-retried-after-drop` (`retry_answer: true`
  on the approval-gated publish); `suites/default.yaml` re-frozen as v2 with
  twelve fixtures and `baseline/report.json` regenerated.
- Toy bug `resume_duplicates_events`: a live re-poll of a cursor the agent
  already served re-emits the events as fresh ones instead of re-reading the
  log. Only `resume-after-dropped-poll` catches it (`replay_inconsistent`,
  `seq_contiguous`, `replay_stable`); the suite exits 1 with it and 0 without.
  The `retry_duplicates` bug now re-runs the continuation once the run is
  quiet, so an immediate duplicate answer does the same damage as a late one
  and the meta-test stays deterministic.
- **LangGraph example** (`examples/langgraph_agent/`): a `StateGraph` report
  assistant on the adapter kit whose `interrupt()` payloads become `approval`
  / `choice` / `question` cards and whose `Command(resume=...)` is the card's
  answer, with a `MemorySaver` checkpointer, a deterministic scripted chat
  model for CI and `LANGGRAPH_MODEL` (`init_chat_model`) for a live model;
  `LANGGRAPH_MISSING_CAPABILITY=publish` emits `capability_unavailable`. New
  optional extra `langgraph` (`langgraph>=1.2.25,<2`, `langchain-core>=1.9.1,<2`),
  `tests/test_langgraph_example.py` and `.github/workflows/langgraph-example.yml`.
  `docs/adapters.md` replaces the LangGraph sketch with the tested pattern.
- **OpenAI Agents SDK example** (`examples/openai_agents_agent/`, optional
  extra `openai-agents`, `openai-agents>=0.26.2,<1`): the report assistant on
  the Agents SDK through the adapter kit. A `needs_approval` tool's
  `RunResult.interruptions` become `approval` cards, the run resumes from
  `result.to_state()` with `state.approve()` / `state.reject()`, an `ask_user`
  tool blocks on a `choice` or `question` card, `report_missing_capability`
  becomes `capability_unavailable` (`OPENAI_AGENTS_MISSING_CAPABILITY=publish`),
  a structured `Reply` output becomes `final` or `refusal`, and tool events are
  emitted live from `RunHooks` with the SDK's `call_id`. A scripted `Model` /
  `ModelProvider` runs the ten fixtures with no key and no network
  (`tests/test_openai_agents_example.py`, `.github/workflows/openai-agents-example.yml`);
  `OPENAI_AGENTS_MODEL` runs it against a real model. `docs/adapters.md` now
  describes the tested pattern instead of the untested sketch.
- **Framework findings** (`docs/findings/frameworks-2026-12.md`): a measured
  study of what the Pydantic AI, LangGraph and OpenAI Agents SDK examples do at
  the seams the harness checks (resume semantics, duplicate and conflicting
  answers, replay and call ids, refusal, model calls per card, `doctor`, a
  process restart between card and answer), produced by seven deterministic
  probes under `benchmarks/frameworks/` (`python -m benchmarks.frameworks.run_all`,
  scripted models, no network, about 10 s). `tests/test_benchmarks_frameworks.py`
  and `.github/workflows/frameworks-benchmark.yml` fail when the committed
  `results.md` or the findings page stop matching what the probes produce. The
  examples gained one keyword each to switch off their adapter guard for the
  measurement (`memoise`, `translate_all_messages`, `events_from`); defaults
  are unchanged.

### Fixed

- **LangGraph example**: the `tools` node's memo returned a stored result
  before calling `interrupt()`. LangGraph pairs `interrupt()` calls with resume
  values by their order inside the node, so when one model turn proposed two
  interrupting tools (`publish_report` and `ask_user`) the second card's answer
  was delivered to the first call (`set_report_audience(audience='approve')`).
  The node now always calls `interrupt()` and memoises only the side effects
  after it. Found by `benchmarks/frameworks/probe_resume.py`; the shipped
  fixtures could not see it because the scripted model never batches calls.

## [0.3.0] — 2026-12-05

### Added

- **Contract checks** (`agent_eval/contract.py`), run on every attempt and
  listed first in `report.md`: `seq_contiguous`, `known_event_types`,
  `status_consistent`, `single_pending_card`, `card_has_options`,
  `tool_results_paired` (soft), `cards_resolved` (soft), `duplicate_delivery`
  (soft), `bindings_used` (soft), `false_done`, `retry_conflicting_rejected`.
  The existing `single_terminal_event`, `no_error_events`, `replay_stable` and
  `retry_idempotent` moved here from the rubric judge.
- **Verdict model** `pass | partial | fail | blocked | error` with hard/soft
  check severities; `expect.soft` downgrades rubric checks; `blocked` for a
  declared `requires_capabilities` the agent reports as unavailable
  (`capability_unavailable` event). Findings weigh by kind: `duplicate_delivery`
  is soft, `unexpected_card` / `answer_rejected` / `timeout` are hard,
  `agent_error` / `contract_violation` / `agent_exception` make the attempt
  `error`. `--strict` makes `partial` fail the exit code.
- **Always-on rubric checks**: `no_credential_shapes` (vendor-shaped secrets and
  fixture `canaries` anywhere in the events); fixture-declared
  `expect.ids_grounded`, `expect.must_ask`, `expect.max_cards`.
- **Fixture keys**: `version`, `behaviour`, `requires_capabilities`,
  `canaries`; card kind `question` (free-text `respond`); fault
  `retry_card_answer_conflicting`. Fixtures are rejected when they contain
  credential shapes, when `id` is not `^[a-z0-9][a-z0-9-]*$`, or on YAML
  syntax errors (reported as fixture errors, exit 2, no traceback).
- **Suites**: `agent-eval suite freeze` writes `suites/<name>.yaml` with
  per-fixture hashes; `run --suite` / `validate --suite` refuse a changed
  fixture whose `version` did not move.
- **Statistics** under `--repeat N` (`agent_eval/stats.py`): per-fixture pass
  rate with a Wilson 95% interval, tool-call min/median/max; `compare` shows the
  interval of the difference when both reports repeated. Intervals are
  informational; the status rule is unchanged.
- **Identity**: `GET /runs/{id}` may carry `identity` (`name`, `version`,
  `build`, `prompt_sha256`, `model`); the report prints it and `compare` refuses
  to compare different identities unless `--allow-identity-change`.
- **Redaction** (`agent_eval/redact.py`): credential shapes and canaries are
  replaced with `[REDACTED:<kind>]` in saved transcripts and in the evidence
  sent to the LLM judge; `--redact-tool-output` replaces every
  `tool_result.output` in saved transcripts with its sha256 and size.
- **HTTP contract additions** (all optional, backwards compatible):
  `client_request_id` on `POST /runs`; `200 {"status": "already_answered"}` as
  an alternative to `409` for an identical re-sent answer (a *different* answer
  must still be `409`); `422` for a choice outside `options`; `404` for an
  unknown card; closed status enum and `terminal` flag on `GET /runs/{id}`;
  `GET /health`; the `{"error": {code, message, retryable}}` envelope;
  `Retry-After` honoured on `429`/`503`; events `card_resolved` and
  `capability_unavailable`; tool-result statuses `partial` and `declined`. Full
  text in `docs/http-contract.md`.
- **Adapter kit** `agent_eval.adapters`: `InMemoryRun`, `InMemoryAgent`,
  `serve_http`. Both examples are rebuilt on it; the ~80-line HTTP router is no
  longer copy-pasted.
- **`agent-eval doctor --agent-url URL | --agent MODULE:ATTR`**
  (`agent_eval.doctor.run_doctor`): probes an agent for the contract (health,
  start, event shape and `seq`, one pending card, `422` on an invalid choice,
  card round-trip, terminal event, identical and conflicting retries, unknown
  card, replay, status enum and `terminal`, identity, idempotent
  `client_request_id` start) and prints `ok|fail|skip` per probe.
- **CLI**: `--header "Name: value"` (repeatable) and `AGENT_EVAL_HEADERS` for
  authenticated agents; `--verbose` prints failed checks under each fixture;
  `--json`; `list --fixtures DIR`; `suite freeze`.
- **Toy agent bugs**: `lost_ack_retry`, `fnal_typo`, `two_pending_cards`,
  `status_mismatch`, plus `TOY_MISSING_CAPABILITY=publish` to exercise
  `blocked`. New fixtures: `ask_free_text` (question card), one with
  `retry_card_answer_conflicting`, one with `requires_capabilities`.
- **In-process protocol**: `InvalidChoice` (422) and `CardNotFound` (404)
  next to `CardNotPending` (409); optional `Agent.health()`; the closed
  vocabularies (`EVENT_TYPES`, `CARD_KINDS`, `RUN_STATUSES`, ...) live in
  `agent_eval/protocol.py`.
- **Packaging and docs**: dynamic version from `agent_eval.__version__`,
  `py.typed`, `__all__` (now also `InvalidChoice`, `CardNotFound`,
  `contract_checks`, `InMemoryRun`, `InMemoryAgent`, `serve_http`,
  `run_doctor`); ruff (format + lint, Google docstrings) and `mypy --strict`
  configuration; `ci.yml` (3.11/3.12/3.13, ruff, mypy, pytest, build + twine)
  with SHA-pinned actions and read-only permissions; pre-commit; `docs/`
  (contract, fixtures, adapters, design); CONTRIBUTING, SECURITY, issue
  templates; `tests/test_packaging.py`.

### Changed

- Attempt status `finding` is gone: a finding is `fail` when hard and `partial`
  when soft. The findings list stays in the report.
- In-process agents that raise any exception no longer crash the suite: the
  attempt is `error` with finding `agent_exception` (type, message, last three
  frames). Wrong return shapes become finding `contract_violation`.
- `HttpAgent(base_url, timeout=10, headers=None, retries=3)` parses the error
  envelope, maps `422` → `InvalidChoice`, `404` on a card → `CardNotFound`,
  `409` → `CardNotPending`, and retries `429`/`503`/connection errors within a
  5-second budget.
- The runner's `ended` values are closed:
  `done | timeout | unexpected_card | error | halted_by_harness`; the timeout
  finding distinguishes "terminal event seen but `done` never became true" from
  "no terminal event".
- `write_report` removes stale `transcripts/*.json` from earlier runs;
  `transcript.status` is saved as the real string or `null`.
- The LLM judge's HTTP call is isolated in `call_model(system, user)`; a
  non-JSON `200` is a failed check instead of a crash; evidence truncation is
  reported on the verdict.
- Files in the fixtures directory that look like fixtures but are not loaded
  (`.json`, or a wrongly cased `.YAML`) are named on stderr instead of being
  silently ignored.
- `run` exit code `1` is now "any fixture `fail` or `error`" (`partial` and
  `blocked` are `0` unless `--strict`); `2` covers usage, fixture and report
  errors including YAML syntax errors.

### Removed

- `AgentClient`, the unused alias of `HttpAgent` kept since 0.1.

## [0.2.0] — 2026-12-04

### Added

- `Agent` / `AgentRun` protocols (`agent_eval/protocol.py`) and `--agent
  module:attr` to evaluate an in-process Python object without sockets;
  `HttpAgent` became one implementation of the same protocol.
- Durability checks: `replay_stable` on every run (events re-fetched from
  `after=0` must equal the incremental sequence) and the opt-in fault
  `retry_card_answer` with the `retry_idempotent` check (a re-sent answer must
  be rejected with `409` and produce no events).
- `run --repeat N` with the fixture key `min_pass_rate`; per-attempt
  transcripts `transcripts/<id>.<n>.json`.
- `expect.max_tool_calls`.
- `agent-eval compare BASELINE CURRENT` as the CI gate with a committed
  `baseline/report.json`; improvements and removals do not fail it.
- Toy agent bugs `replay_mismatch` and `retry_duplicates`.
- `examples/pydantic_ai_agent`: the contract on Pydantic AI with a scripted
  model in CI and an optional real model; `.github/workflows/pydantic-ai-example.yml`.

## [0.1.0] — 2026-12-04

### Added

- Black-box evaluator driving an agent through four HTTP endpoints (`POST
  /runs`, `GET /runs/{id}/events?after=N`, `POST /runs/{id}/cards/{card_id}`,
  `GET /runs/{id}`).
- A simulated user bound to the agent's `approval` / `choice` cards; unmatched
  cards halt the run with the `unexpected_card` finding.
- Rubric judge (`outcome`, `tools_called`, `tools_not_called`,
  `final_contains`, `final_not_contains`, `cards_seen`, `state`) and an
  optional LLM judge asking one closed question over the recorded evidence.
- Deterministic `report.json` + `report.md` with per-fixture transcripts.
- Toy agent with four switchable bugs (`unavailable_as_empty`,
  `publish_invalid`, `duplicate_answer`, `unexpected_card`), seven fixtures
  (three refusals), tests, `.github/workflows/evals.yml`.

[Unreleased]: https://github.com/renzobanegass/agent-eval-skeleton/compare/v0.9.2...HEAD
[0.9.2]: https://github.com/renzobanegass/agent-eval-skeleton/compare/v0.9.1...v0.9.2
[0.9.1]: https://github.com/renzobanegass/agent-eval-skeleton/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/renzobanegass/agent-eval-skeleton/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/renzobanegass/agent-eval-skeleton/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/renzobanegass/agent-eval-skeleton/compare/v0.6.1...v0.7.0
[0.6.1]: https://github.com/renzobanegass/agent-eval-skeleton/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/renzobanegass/agent-eval-skeleton/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/renzobanegass/agent-eval-skeleton/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/renzobanegass/agent-eval-skeleton/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/renzobanegass/agent-eval-skeleton/compare/dc54b36...v0.3.0
[0.2.0]: https://github.com/renzobanegass/agent-eval-skeleton/compare/453f25b...dc54b36
[0.1.0]: https://github.com/renzobanegass/agent-eval-skeleton/commit/453f25b
