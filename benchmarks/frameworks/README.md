# Framework probes

Small, deterministic scripts that measure what the five framework examples
(`examples/pydantic_ai_agent`, `examples/langgraph_agent`,
`examples/openai_agents_agent`, `examples/crewai_agent`,
`examples/claude_agent_sdk_agent`) do at the seams the harness checks. The write-up
with interpretation is [docs/findings/frameworks-2026-12.md](../../docs/findings/frameworks-2026-12.md);
this directory is the part you run.

```bash
uv venv --python 3.12 .venv && source .venv/bin/activate
uv pip install -e ".[dev,pydantic,langgraph,openai-agents,crewai,agent-sdk]"

python -m benchmarks.frameworks.run_all            # print every table as markdown (about 30 s)
python -m benchmarks.frameworks.run_all --check    # exit 1 if a number differs from results.md
python -m benchmarks.frameworks.run_all --write    # regenerate results.md after a deliberate change
python -m benchmarks.frameworks.run_all --timings  # wall time per probe on stderr
```

`results.md` is the committed output. `tests/test_benchmarks_frameworks.py` runs
`--check` so the findings page cannot drift from what the code produces; the
version header is reported but not compared, the tables are.

## What runs

| Module | Question | How |
|---|---|---|
| `probe_resume.py` | After a card, are the tools before it executed again? | the twelve fixtures through the harness with each example's guard on and off; LangGraph also with a scripted model that proposes two interrupting tools in one turn |
| `probe_duplicate_answer.py` | Who refuses a duplicated or conflicting answer? | 2a: the harness's `retry_card_answer` faults; 2b: each framework's own resume API called twice, from the same object and from state loaded twice, then with the opposite decision |
| `probe_replay_ids.py` | Is `after=0` identical to the live stream; do tool events carry the framework's call ids? | transcripts of the twelve fixtures |
| `probe_refusal.py` | How does each framework say "I will not", with what side effects before it? | the three refusal fixtures plus a description of the mechanism in each example |
| `probe_model_calls.py` | How many model calls per fixture and per card? | the scripted model wrapped at the framework's model interface; the count is read when each card is posted |
| `probe_doctor.py` | `agent-eval doctor` over HTTP | each example's `serve_http` on a free port |
| `probe_restart.py` | Does the paused run survive a process restart? | serialise what the framework offers, rebuild the framework objects, resume |

`_common.py` builds an instrumented example: the module-level `METRICS` dict is
replaced by a counting dict (every `fetch_metrics` body execution is counted
without touching the tools), the scripted model is wrapped (`WrapperModel`,
`BaseChatModel._generate`, `Model.get_response`, `BaseLLM.call`) so every model
request is counted (the Claude Agent SDK column reads the CLI's `num_turns`
instead), and `published_count` in the run's public state is the tool's own
count of `publish_report` executions. The harness is the real one
(`agent_eval.runner.run_fixture` with the `RubricJudge`), with short poll and
settle intervals because the agents are in-process (the SDK example spawns one
fake `claude` per run).

## The guard flags

Each example gained one keyword argument on `make_agent` / its `ReportRun` so a
probe can switch off the thing the adapter does to stay correct across a card.
Defaults are unchanged; nothing in the examples' servers or tests uses them.

| Example | Flag | Default behaviour it disables |
|---|---|---|
| Pydantic AI | `translate_all_messages=True` | translating only `result.new_messages()` after each turn |
| LangGraph | `memoise=False` | the per-`tool_call_id` memo that keeps a replayed `tools` node from running a tool twice |
| OpenAI Agents SDK | `events_from="new_items"` | emitting tool events from `RunHooks` instead of from `result.new_items` |
| CrewAI | `tool_cache=True` | turning off CrewAI's tool cache (on by default), which serves a repeated identical call without running the tool or emitting events; the scripted model never repeats a call, so the rows are identical and the flag waits for a live model |
| Claude Agent SDK | `preapprove_server=True` | leaving `allowed_tools` empty so every MCP call reaches `can_use_tool`; pre-approving `mcp__report` makes Claude Code run every report tool unasked and the approval card never appears |

## The Claude Agent SDK column

The SDK example's model is the `claude` process the SDK spawns, so the probes run it
on `tests/fake_clis/fake_claude_sdk.py`: a stand-in that speaks the SDK's control
protocol (`initialize`, `can_use_tool` with a `tool_use_id`, `mcp_message` for the
in-process server, the stream-json messages and the `result`) and replays the same
decision table as the other stand-ins. Everything the column measures is the
adapter, the SDK and the protocol; only the model is a double. Model calls for that
column are the `num_turns` the CLI reports in its result, and the per-card split in
5b is `-` because the SDK does not expose where turns fall around a permission
request. `CLAUDE_AGENT_SDK_AGENT_CLI=$(which claude)` points the probes at a real
Claude Code (on the user's login; the numbers are then the model's).

## Running the probes against a live model

Nothing here needs a key. The examples read `PYDANTIC_AI_MODEL`,
`LANGGRAPH_MODEL`, `OPENAI_AGENTS_MODEL` and `CREWAI_AGENT_MODEL`; when set,
`_common.build()` wraps whatever `build_model()` / `build_run_config()` /
`build_llm()` returns, so the same probes run against a real model:

```bash
PYDANTIC_AI_MODEL=anthropic:claude-sonnet-5-5 ANTHROPIC_API_KEY=... \
LANGGRAPH_MODEL=anthropic:claude-sonnet-5-5 \
OPENAI_AGENTS_MODEL=gpt-5 OPENAI_API_KEY=... \
CREWAI_AGENT_MODEL=anthropic/claude-sonnet-5-5 \
CLAUDE_AGENT_SDK_AGENT_CLI="$(which claude)" \
python -m benchmarks.frameworks.run_all
```

Expect differences: a live model words answers differently (fixtures may
`fail` on `final_contains`), may batch tool calls, and will not be deterministic,
so `--check` is meaningless there. Probe 1's "two interrupting calls in one
turn" and the framework-only probes (2b, 7) always use the scripted model
because they need a known sequence of tool calls.

## Scope and style

- `benchmarks/` is outside `mypy --strict` (`[tool.mypy] files = ["agent_eval"]`),
  like `examples/` and `tests/`; `ruff` covers it with docstrings optional
  (`per-file-ignores`).
- No ids, timings or random values are printed, so the output is byte-identical
  across runs.
- The versions in the header are what is installed; `pyproject.toml` pins the
  ranges (`pydantic-ai-slim>=2.78,<3`, `langgraph>=1.2.25,<2`,
  `langchain-core>=1.9.1,<2`, `openai-agents>=0.26.2,<1`, `crewai>=1.6.1,<2`,
  `claude-agent-sdk>=0.2.190,<1`).
