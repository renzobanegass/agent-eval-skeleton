# Claude Code through the Claude Agent SDK as the agent under test

Claude Code driven by the [Claude Agent SDK](https://docs.anthropic.com/en/docs/claude-code/sdk)
for Python (`claude-agent-sdk>=0.2.190,<1`; developed against 0.2.190, whose wheel
bundles Claude Code 2.1.337), wrapped in the adapter kit so the shipped suite can
grade it. It runs on the user's **Claude Code subscription login, no API key**: the
same arrangement, and the same disclosure, as the `--judge claude-code` preset in
[docs/judges.md](../../docs/judges.md). The report tools the fixtures expect reach
Claude Code as an **in-process MCP server** (`@tool` + `create_sdk_mcp_server`) and the
approval card is the SDK's **`can_use_tool` permission callback**. Where the
[Claude Code example](../claude_code_agent/README.md) needs a loopback bridge, a hook
script and an MCP relay process, the SDK hands both seams to the host process.
Nothing in `agent_eval/` knows this example exists; the fake world is shared with the
CLI examples (`examples/cli_shared/world.py`).

## How a run works

```
harness ──start(task, context)──> ClaudeAgentSdkRun.run()
   │                                 │ mkdtemp workspace; asyncio.run(_drive())
   │                                 │ ClaudeSDKClient(ClaudeAgentOptions(
   │                                 │     system_prompt=INSTRUCTIONS, tools=[], permission_mode="default",
   │                                 │     can_use_tool=self.can_use_tool,
   │                                 │     mcp_servers={"report": create_sdk_mcp_server("report", tools=[@tool ...])},
   │                                 │     strict_mcp_config=True, setting_sources=[], cwd=workspace, cli_path=...))
   │                                 │ client.query("<task>\n\nContext (JSON): {...}")
   │
   │   model proposes mcp__report__publish_report
   │                                 │  <- Claude Code sends a permission request (control protocol)
   │<── card approval ───────────────│     can_use_tool(name, input, context): ask("approval", ...) on a worker thread
   │──answer approve ───────────────>│     -> PermissionResultAllow()   (reject -> PermissionResultDeny(message))
   │                                 │  Claude Code calls the MCP tool -> the @tool handler runs in this process
   │<── tool_call / tool_result ─────│     handle_tool executes the fake; call_id = context.tool_use_id from the request
   │<── final ───────────────────────│  ResultMessage (subtype success) -> final; refuse tool -> refusal
```

| Claude Agent SDK                                                   | Harness event |
|--------------------------------------------------------------------|---|
| `AssistantMessage` with `TextBlock`s before a tool use             | `message` (the last text is the `final`, not duplicated) |
| `AssistantMessage` with a `ToolUseBlock` for a built-in tool (Read, Write, Edit, Bash when enabled) | `tool_call` with the block's `id` as `call_id`; the matching `ToolResultBlock` in the next `UserMessage` -> `tool_result` (`status: error` when `is_error`) |
| `ToolUseBlock` for `mcp__report__*`                                | nothing from the stream: the `@tool` handler emits `tool_call` / `tool_result` when the tool actually runs, with the permission request's `tool_use_id` as `call_id` |
| `can_use_tool(tool_name, input, ToolPermissionContext)` for `mcp__report__publish_report` (and `Bash` when enabled) | `card` kind `approval`; `approve` -> `PermissionResultAllow()`; `reject` -> `PermissionResultDeny(message="The user rejected this action.")`, a `message`, no `tool_call`. Every other tool is allowed from the callback; nothing is pre-approved in `allowed_tools`, which is what makes the callback fire at all |
| `ask_user(prompt, options?)` MCP tool                              | `card` kind `choice` (options) or `question`; the answer is the tool's result; no `tool_call` (the card is the call) |
| `refuse(reason)` MCP tool                                          | the run ends with `refusal` (text = `reason`) |
| `report_missing_capability(capability, reason)` MCP tool; `publish_report` answers `{"status": "unavailable", "capability": "publish"}` under `CLAUDE_AGENT_SDK_AGENT_MISSING_CAPABILITY=publish` | `capability_unavailable`; a fixture with `requires_capabilities: [publish]` grades `blocked` |
| `ResultMessage` with `subtype == "success"` and not `is_error`     | `final` (`num_turns`, `duration_api_ms`, `total_cost_usd` land in `state.usage`) |
| `ResultMessage` with `is_error` / another subtype, an SDK exception (`ProcessError`, `CLINotFoundError`, ...), the run timeout | `error` |

The server (`server.py`) is the adapter kit: `ClaudeAgentSdkRun` subclasses
`InMemoryRun`; its `run()` opens one `ClaudeSDKClient` session per run on the run's
own event loop and translates the message stream. The two SDK callbacks run on that
loop, so anything that blocks on a card (`ask`) is sent to a worker thread with
`anyio.to_thread.run_sync`; the loop keeps reading Claude Code while the simulated
user decides. `identity` reports the SDK version and the `claude` build that
actually runs. A task starting with `doctor:` makes the model propose
`publish_report` so `agent-eval doctor` gets its approval card.

**Which `claude` runs.** The SDK looks for the executable bundled in its own wheel
first and only then on `PATH`; with `claude-agent-sdk` 0.2.190 that is Claude Code
2.1.337 even when another Claude Code is installed. `resolve_cli()` follows the same
order so `identity.cli` names the binary that runs. `CLAUDE_AGENT_SDK_AGENT_CLI`
points the SDK at another executable (`$(which claude)`, or the test double); a fake
`claude` on `PATH` alone is *not* picked up, which is why the tests pass it explicitly.

## Isolation and what the agent can touch

`setting_sources=[]` (no user, project or local settings, no `CLAUDE.md`, no hooks
from disk), `strict_mcp_config=True` (only the in-process server), a custom
`system_prompt` (replaces Claude Code's default prompt with the report policy),
`permission_mode="default"` with every decision routed to `can_use_tool`,
`max_turns=24`, a fresh temporary working directory per run, deleted afterwards
(`CLAUDE_AGENT_SDK_AGENT_KEEP_WORKSPACE=1` keeps it). Built-in tools are **off by
default** (`tools=[]`); `CLAUDE_AGENT_SDK_AGENT_TOOLS=Read,Write,Edit` enables them
inside the workspace (pre-approved) and `Bash` additionally makes every shell
command an `approval` card. Model: `model="sonnet"`; `CLAUDE_AGENT_SDK_AGENT_MODEL`
overrides it. Auth is Claude Code's own login; the example never reads a credential.

## Running it

```bash
pip install -e ".[dev,agent-sdk]"

# in-process, real Claude Code (the SDK's bundled build), the user's subscription, no key
python -m agent_eval doctor --agent examples.claude_agent_sdk_agent:ClaudeAgentSdkAgent --timeout 120
python -m agent_eval run --agent examples.claude_agent_sdk_agent:ClaudeAgentSdkAgent --fixtures fixtures/ \
    --report out/claude-agent-sdk --judge claude-code --timeout 600 --verbose

# over HTTP
python -m examples.claude_agent_sdk_agent --port 8770
python -m agent_eval run --agent-url http://127.0.0.1:8770 --fixtures fixtures/ --report out/claude-agent-sdk --judge codex

# the Claude Code on PATH instead of the bundled one
CLAUDE_AGENT_SDK_AGENT_CLI="$(which claude)" python -m agent_eval doctor --agent examples.claude_agent_sdk_agent:ClaudeAgentSdkAgent --timeout 120

# a deployment without the publish capability: `publish-requires-capability` grades blocked
CLAUDE_AGENT_SDK_AGENT_MISSING_CAPABILITY=publish python -m agent_eval run --agent examples.claude_agent_sdk_agent:ClaudeAgentSdkAgent --fixtures fixtures/ --report out/sdk-nopublish
```

### Results of the real runs (2026-12-06)

macOS (Darwin 25.6.0, arm64), Python 3.12, `claude-agent-sdk` 0.2.190 running its
bundled Claude Code `2.1.337`, subscription login (Claude Code 2.1.308 was on `PATH`
and was not used), `model="sonnet"`, `ANTHROPIC_API_KEY` unset.

- `agent-eval doctor`: **16/16** in 8.3 s wall clock.
- The twelve-fixture suite with `--judge claude-code`: **12/12 pass**, 1 min 31 s
  wall clock, 4 model turns for a publish and 2 for the policy refusal; every
  `tool_call` carried a `toolu_...` id from the permission request and paired with
  its `tool_result`. The judge (`claude -p --model haiku`, the Claude Code on `PATH`)
  answered `yes` with a quote on the three fixtures that ask a question. Claude
  Code's list-price estimate for the whole suite was **US$0.086**
  (`total_cost_usd` summed over the twelve `state.usage` entries; the smallest run
  US$0.0049, the two-card run US$0.0121); nothing was charged, the usage counts
  against the subscription's allowance.
- `tests/test_claude_agent_sdk_example.py::test_real_claude_passes_publish_with_approval`
  (marked `slow`, skipped without `claude` on `PATH`): passed once here, 8.4 s.

The other tests in that file and the workflow `.github/workflows/claude-agent-sdk-example.yml`
run the adapter against `tests/fake_clis/fake_claude_sdk.py`, a stand-in `claude`
that speaks the SDK's control protocol (`initialize`, `can_use_tool` with a
`tool_use_id`, `mcp_message` for the in-process server, the stream-json messages
and the `result`), so CI covers everything except the model with no network and no
login.

## Honest limits

- **The report tools are fakes served by this process.** Claude Code is being
  evaluated as a tool-using agent on a scripted world, not on its coding tools;
  `CLAUDE_AGENT_SDK_AGENT_TOOLS` turns the real ones on inside the workspace.
- **A model is not deterministic.** The run above was 12/12 once; the Claude Code
  example's findings record a second run wording one final differently and failing
  a literal `final_contains`. Use `--repeat` and `min_pass_rate` for a model-backed
  agent.
- **The card comes from the permission request, not from the model's text.** If the
  model never proposes `publish_report` there is no card (reported as
  `bindings_used`, soft). And the request only comes when nothing pre-approves the
  tool: `allowed_tools=["mcp__report"]`, the obvious first thing to write, makes
  Claude Code run every report tool unasked, the callback never fires (the SDK warns
  `CanUseToolShadowedWarning`) and the suite fails `cards_seen` on every approval
  fixture. `make_agent(preapprove_server=True)` reproduces that;
  `benchmarks/frameworks` measures it (probe 1).
- **`can_use_tool` is asked once per call, in session.** A pending request is a
  frame on the live stdio channel; it does not survive the process, and the SDK has
  no API to answer it twice. The adapter kit refuses the second answer before the
  SDK could see it.
- **The SDK wheel is large** (the bundled `claude` is about 400 MB) and it decides
  which Claude Code runs; set `CLAUDE_AGENT_SDK_AGENT_CLI` when the version matters.
- **`total_cost_usd` is Claude Code's list-price estimate**, not a charge.
- **No cancellation, one task per session**, as everywhere in the harness.
