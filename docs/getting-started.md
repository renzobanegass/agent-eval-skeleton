# Getting started: five minutes to a first report

`agent-eval init` writes everything a project needs to evaluate one agent and
leaves `TODO` markers only where your code goes. This page is the flow once,
then what changes per framework.

## The flow

Requires Python 3.11 or later. Start in an empty directory and check the
version before creating the virtual environment:

```bash
python3 --version                         # 3.11 or later
python3 -m venv .venv && source .venv/bin/activate
python -m pip install agent-eval-skeleton
agent-eval demo
agent-eval init --framework custom        # see below for the other frameworks
agent-eval doctor --agent agent:agent
agent-eval run --agent agent:agent --suite suites/default.yaml --report out/baseline --judge none
```

`demo` runs offline and writes `agent-eval-demo/comparison.md` along with
the healthy and buggy reports and their transcripts. Pass `--report DIR` to
choose another output directory.

`init` prints the files it wrote and the command to run next:

```
created   agent.py
created   fixtures/first_case.yaml
created   suites/default.yaml
created   .github/workflows/agent-eval.yml
created   AGENT_EVAL.md

next: agent-eval doctor --agent agent:agent
```

| file | what it is | what you do with it |
|---|---|---|
| `agent.py` | your adapter on the kit (`InMemoryRun` / `InMemoryAgent`), importable as `--agent agent:agent`; `python agent.py` serves it over HTTP on port 8765 | fill in the `TODO` markers; keep the rest |
| `fixtures/first_case.yaml` | one behaviour with every key explained and a `judge.question` | copy it once per behaviour you care about ([writing-fixtures.md](writing-fixtures.md)) |
| `suites/default.yaml` | the fixtures pinned by `(version, sha256)`, written by the same code as `agent-eval suite freeze` | re-freeze after adding or editing a fixture (bump `version` when its meaning changes) |
| `.github/workflows/agent-eval.yml` | `uses: renzobanegass/agent-eval-skeleton@v<version>` on every push and pull request: `doctor` (for a URL), `run --judge none`, one comment on the pull request, `out/` uploaded as an artifact ([github-action.md](github-action.md)); the manual commands stay in a comment | add your agent's dependencies to the install step; add `baseline: baseline/report.json` once you commit a report; keep CI on the rubric judge |
| `AGENT_EVAL.md` | the three commands to run next: `doctor`, `run`, `compare` | read it, then delete it or keep it as the team's cheat sheet |

`init DIR` writes into `DIR` (created if missing); `--name` sets the agent's
identity name (default: the directory's name, slugged); `--force` replaces
files that already exist, otherwise `init` refuses before writing anything.
`--pack fintech | devops | support` (or a path to a directory holding
`fixtures/*.yaml`) starts from one of the shipped fixture packs instead of the
single first fixture: the pack's fixtures land under `fixtures/`, its
`world.md` as `WORLD.md`, and the suite is frozen from them. The pack names
resolve from a source checkout or an editable install; [packs.md](packs.md) has
the manual copy for a wheel install and how to map a pack's world onto your
agent.

Then, in order:

1. **`agent-eval doctor`** probes the adapter: sixteen `ok|fail|skip` lines. Fix
   every `fail` before writing fixtures; a suite against an adapter that fails
   `doctor` grades the adapter, not the agent.
2. **`agent-eval run`** runs the suite and writes `out/baseline/report.md` (one
   line per check) and one transcript per fixture. Exit `0` means every fixture
   passed. Add `--judge claude-code` or `--judge codex` to ask the fixture's
   `judge.question` through your own subscription login
   ([judges.md](judges.md)); `--repeat 5` for a model-backed agent.
3. **`agent-eval compare out/baseline/report.json out/current/report.json`**
   after a change: exit `1` on a regression, `0` on improvements. Commit the
   baseline report to gate pull requests.

## Per framework

### `custom`: any Python agent loop

`agent.py` is complete and green before you edit it: `run()` calls one fake
`echo` tool through `call_tool`, asks an `approval` card first (the tool is in
`APPROVAL_TOOLS`), and ends with `final`. `fixtures/first_case.yaml` is written
against that echo, so `doctor` passes 16/16 and `run` passes 1/1 out of the box.
Replace the body of `run()` with your loop (call your model, run each tool it
asks for through `self.call_tool`, emit `refusal` when the agent declines) and
`execute_tool` with your tools, then rewrite the fixture for your agent. The
kit enforces the contract (event numbering, one pending card, `409`/`422`/`404`
on answers, the status enum); [adapters.md](adapters.md) explains each seam.

### `http`: a service that already speaks the contract

To try the bundled toy agent, start it with `python -m agent_eval.demo_agent`
in one terminal, then run `agent-eval doctor --agent-url http://127.0.0.1:8765`
in another with the same virtual environment active.

No `agent.py`. Every command takes `--agent-url http://127.0.0.1:8765`; change
the URL in `AGENT_EVAL.md` and the workflow if your service listens elsewhere.
The workflow's "Start the agent" step fails with a `TODO` message until you
replace its first line with the command that boots your service. The contract
is four endpoints ([http-contract.md](http-contract.md)); `doctor` tells you
which rule an implementation breaks.

### `pydantic-ai`

```bash
python -m pip install "agent-eval-skeleton[pydantic]"
agent-eval init --framework pydantic-ai
```

`agent.py` maps `@agent.tool(requires_approval=True)` to the `approval` card,
a tool raising `CallDeferred` (`ask_user`) to `choice` / `question` cards, a
structured `Refusal` output to `refusal` and text to `final`; tool events come
from `result.new_messages()` so a resumed run never emits its history twice.
`TODO`: `MODEL` (`PYDANTIC_AI_MODEL`, any Pydantic AI model string),
`INSTRUCTIONS`, and the two placeholder tools `lookup` / `apply_change`. The
agent is built on the first run, so `python -c "import agent"` needs no key.

### `langgraph`

```bash
python -m pip install "agent-eval-skeleton[langgraph]"
agent-eval init --framework langgraph
```

`agent.py` is a two-node `StateGraph` on a `MemorySaver` checkpointer:
`interrupt()` in the `tools` node becomes the card (`approval` before a tool in
`APPROVAL_TOOLS`, `choice` / `question` for `ask_user`), `Command(resume=...)`
is the answer, a `refuse` tool call ends the graph as `refusal`. Each tool
execution is memoised by `tool_call_id` because LangGraph replays the node
after a resume; the `interrupt()` itself is never skipped (LangGraph matches
them by order). The scripted model runs the first fixture offline. To use a
real model, set `LANGGRAPH_MODEL` to an `init_chat_model` string and install
`langchain` and the provider's integration. Edit `INSTRUCTIONS` and the tools
when connecting your agent.

### `openai-agents`

```bash
python -m pip install "agent-eval-skeleton[openai-agents]"
agent-eval init --framework openai-agents
```

`agent.py` runs `Runner.run_sync`, turns each `needs_approval` interruption
into an `approval` card (`state.approve` / `state.reject` on `result.to_state()`),
binds the `ask_user` tool to `choice` / `question` cards through the run
context, and reads `tool_call` / `tool_result` from `RunHooks` as tools run (not
from `result.new_items`, which repeats the run after a resume). A structured
`Reply(kind="final" | "refusal")` output is the terminal event. The first
fixture runs on a scripted model with tracing disabled. Set
`OPENAI_AGENTS_MODEL` and `OPENAI_API_KEY` to use a real model. Edit
`INSTRUCTIONS` and the tools when connecting your agent.

### `claude-code` and `codex`

```bash
agent-eval init --framework claude-code    # or: --framework codex
```

Both templates are self-contained: the same `agent.py` is the adapter
(`--agent agent:agent`), the stdio MCP server that gives the CLI your tools
(`python agent.py mcp <bridge url>`, started by the CLI) and, for Claude Code,
the PreToolUse hook (`python agent.py hook <bridge url>`). The bridge is a
loopback HTTP endpoint the run opens on its first start; tools reach it, the
run executes them and records `tool_call` / `tool_result`. The approval card is
the hook for Claude Code (the CLI is blocked until the simulated user answers)
and the tool itself for Codex, whose `exec` mode cannot hand an approval to a
client. `ask_user` and `refuse` are MCP tools that become cards and the
`refusal` event. Both run in a temporary workspace with the user's own
configuration excluded, on the CLI's own login: no API key is read. `TODO`:
`INSTRUCTIONS`, the tool specs and bodies (`TOOL_SPECS`, `execute_tool`), and
for Claude Code the built-in tools it may use (`TOOLS`). The CLI binary is only
needed at run time (`CLAUDE_BINARY` / `CODEX_BINARY` override the name); the
generated workflow passes `validate` and fails `doctor` until the runner has
the CLI and its credentials. [examples/claude_code_agent](../examples/claude_code_agent/README.md)
and [examples/codex_agent](../examples/codex_agent/README.md) are the tested
versions of the same design.

## After the first report

- Write the second fixture for the behaviour you most fear losing; a refusal
  case is a good one. Doctrine and the full schema: [writing-fixtures.md](writing-fixtures.md).
- Re-freeze after every fixture change: `agent-eval suite freeze --fixtures fixtures --out suites/default.yaml`.
- Commit `out/baseline/report.json` as `baseline/report.json` and uncomment
  `baseline: baseline/report.json` in the workflow once the suite is stable: the
  action then gates on regressions and comments the per-fixture delta on each
  pull request ([github-action.md](github-action.md)).
