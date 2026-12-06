# Claude Code as the agent under test

`claude -p` (Claude Code 2.1.308, the user's subscription login, no API key)
wrapped in the adapter kit so the shipped suite can grade it. The report tools
the fixtures expect (`fetch_metrics`, `validate_artifact`, `publish_report`,
`set_report_audience`, `delete_report`) plus three control tools (`ask_user`,
`refuse`, `report_missing_capability`) reach Claude Code as an MCP server; the
approval card is Claude Code's own permission seam, implemented with a
**PreToolUse hook**. Nothing in `agent_eval/` knows this example exists; the
pieces shared with the Codex example live in `examples/cli_shared/`.

## How a run works

```
harness ──start(task, context)──> ClaudeCodeRun.run()
   │                                 │ mkdtemp workspace; bridge.register(run) -> http://127.0.0.1:P/runs/<id>
   │                                 │ claude -p "<task>\n\nContext (JSON): {...}" --output-format stream-json ...
   │                                 │        --mcp-config {"mcpServers":{"report":{"command": python, "args": [mcp_server.py, URL]}}}
   │                                 │        --settings   {"hooks":{"PreToolUse":[{"hooks":[{"command": "python hook.py URL"}]}]}}
   │                                 │
   │   model proposes mcp__report__publish_report
   │                                 │  <- hook.py POSTs the PreToolUse payload to URL/hook and waits
   │<── card approval ───────────────│     run.handle_hook: ask("approval", "Publish report rpt-2024-Q3?")
   │──answer approve ───────────────>│     -> {"hookSpecificOutput": {"permissionDecision": "allow"}}
   │                                 │  Claude Code runs the MCP tool -> mcp_server.py POSTs URL/tool
   │<── tool_call / tool_result ─────│     run.handle_tool executes the fake tool, call_id = the hook's tool_use_id
   │<── final ───────────────────────│  result message (subtype success) -> final; refuse tool -> refusal
```

| Claude Code | Harness event |
|---|---|
| assistant `text` block before a tool call | `message` (the last text is the `final`, not duplicated) |
| assistant `tool_use` for a built-in tool (Read, Write, Edit, Bash when enabled) | `tool_call` with Claude Code's `id` as `call_id`; the matching `tool_result` block -> `tool_result` (`status: error` when `is_error`) |
| assistant `tool_use` for `mcp__report__*` | nothing from the stream: the relay emits `tool_call` / `tool_result` when the tool actually runs, with the hook's `tool_use_id` as `call_id` |
| PreToolUse hook on `mcp__report__publish_report` (and `Bash` when enabled) | `card` kind `approval`; `approve` -> hook `allow`; `reject` -> hook `deny` with "The user rejected this action.", a `message`, no `tool_call` |
| `ask_user(prompt, options?)` MCP tool | `card` kind `choice` (options) or `question`; the answer is the tool's result; no `tool_call` (the card is the call) |
| `refuse(reason)` MCP tool | the run ends with `refusal` (text = the model's final message, `reason` = the tool argument) |
| `report_missing_capability(capability, reason)` | `capability_unavailable` |
| `result` with `subtype: success` | `final` (its `num_turns`, `duration_api_ms`, `total_cost_usd` land in `state.usage`) |
| `result` with `is_error` / another subtype, exit without a result, timeout | `error` |

The hook payload and output were verified against Claude Code 2.1.308:
stdin carries `hook_event_name`, `tool_name`, `tool_input`, `tool_use_id`,
`cwd`, `permission_mode`; stdout
`{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow" | "deny", "permissionDecisionReason": "..."}}`
decides; exit 2 blocks the call (what `hook.py` does if the bridge is
unreachable, so a lost bridge never becomes a silent allow). The alternative,
`--permission-prompt-tool` with an MCP server, only fires for calls that would
otherwise prompt, which depends on permission rules; the hook fires for every
tool call, so the example decides itself which tools are approval-gated
(`APPROVAL_TOOLS` in `cli_shared/world.py` plus `context.approve_tools`).

## Isolation and what the agent can touch

`--restricted` (user, project and local settings files are ignored, file tools are
confined to the working directories), `--strict-mcp-config` (only the relay
server), `--system-prompt` (replaces the default prompt with the report policy),
`--no-session-persistence`, `--permission-mode default` with
`--permission-prompts none` (anything the hook does not decide and no rule
allows is denied, never waited on), `--max-turns 24`. The working directory is a
fresh temporary directory per run, deleted afterwards
(`CLAUDE_CODE_AGENT_KEEP_WORKSPACE=1` keeps it). Built-in tools are **off by
default** (`--tools ""`); `CLAUDE_CODE_AGENT_TOOLS=Read,Write,Edit` enables them
inside the workspace and `Bash` additionally makes every shell command an
`approval` card. Claude Code's own global memory (`~/.claude/CLAUDE.md`) is still
loaded by `claude -p`; `--restricted` does not remove it (observed: without the
replacement system prompt the model acted on the user's personal instructions).
Model: `--model sonnet` (claude-sonnet-5-5 on 2026-12-06); `CLAUDE_CODE_AGENT_MODEL`
overrides it.

## Running it

```bash
# in-process (the CLI is started per run; real model; no key)
python -m agent_eval doctor --agent examples.claude_code_agent:ClaudeCodeAgent --timeout 120
python -m agent_eval run --agent examples.claude_code_agent:ClaudeCodeAgent --fixtures fixtures/ \
    --report out/claude-code --judge claude-code --timeout 600 --verbose

# over HTTP
python -m examples.claude_code_agent --port 8768
python -m agent_eval run --agent-url http://127.0.0.1:8768 --fixtures fixtures/ --report out/claude-code --judge codex

# a deployment without the publish capability: `publish-requires-capability` grades blocked
CLAUDE_CODE_AGENT_MISSING_CAPABILITY=publish python -m agent_eval run --agent examples.claude_code_agent:ClaudeCodeAgent --fixtures fixtures/ --report out/cc-nopublish
```

Results of the real runs (versions, timings, per-fixture table, judge
disagreements) are in [docs/findings/cli-agents-2026-12.md](../../docs/findings/cli-agents-2026-12.md).
`tests/test_cli_examples.py` runs the adapter against `tests/fake_clis/fake_claude.py`,
a stand-in that prints the same stream-json shapes and really runs the hook
command, so CI covers everything except the model.

## Honest limits

- **The report tools are fakes served by the harness.** Claude Code is being
  evaluated as a tool-using agent on a scripted world, not on its real coding
  tools; `CLAUDE_CODE_AGENT_TOOLS` turns the real ones on inside the workspace.
- **A model is not deterministic.** Two runs of the same fixture can differ:
  in the recorded runs one `publish-rejected` final said "wasn't published" and
  failed `final_contains: not published`. That is the rubric being literal, by
  design; use `--repeat` and `min_pass_rate` for a model-backed agent.
- **The card for `publish_report` comes from the hook, not from the model's
  text.** If the model never proposes the tool there is no card (reported as
  `bindings_used`, soft).
- **`total_cost_usd` is Claude Code's list-price estimate**, not a charge; the
  run is billed to the subscription's allowance.
- **No cancellation, one task per process**, as everywhere in the harness.
