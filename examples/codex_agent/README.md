# Codex CLI as the agent under test

`codex exec --json` (Codex CLI 0.167.2, the user's ChatGPT login, no API key)
wrapped in the adapter kit. Same fake report tools as the Claude Code example,
attached as an MCP server through `-c mcp_servers.report...`; same bridge, same
relay (`examples/cli_shared/`). What differs is the approval path, because
`codex exec` has none a client could answer.

## Approvals in exec mode, measured

- `codex exec` runs with `approval_policy = "never"`. A shell command that would
  need approval is simply not run (observed: under `-s read-only` the model
  reported "the shell blocked the write").
- An MCP tool call that needs approval fails with
  `MCP tool call requires approval, but approval policy is never` (observed on
  the first attempt: every `fetch_metrics` call failed and the model gave up).
  The server's tools are therefore pre-approved with
  `-c mcp_servers.report.default_tools_approval_mode="approve"`, a key found in
  the app-server schema (`codex app-server generate-json-schema`), and verified.
- Codex's interactive approval exists only in the TUI and in the `codex
  app-server` JSON-RPC protocol (`item/commandExecution/requestApproval`,
  `item/fileChange/requestApproval`, answered with `accept` / `decline`); there
  is no request for MCP tool calls among its server requests in 0.167.2, so even
  that path would not have gated `publish_report`. Codex hooks (`PreToolUse`,
  `PermissionRequest`) exist but need persisted trust or
  `--dangerously-bypass-hook-trust`, and the documentation does not say whether
  they run under `exec`; not pursued.

So the **approval card is asked by the tool**: when `publish_report` reaches the
bridge, the run emits the `approval` card and blocks the MCP call until the
simulated user answers; on `reject` it returns
`{"status": "declined", "reason": "The user rejected this action."}` to the model,
emits a `message` and records no `tool_call` (`CliRun.gate_in_tool = True`). The
card still precedes the side effect and the fixtures' semantics hold; what is
**not** exercised is Codex's own permission layer, and the findings say so.

## Event mapping

| `codex exec --json` | Harness event |
|---|---|
| `item.completed` with `agent_message` | `message` (prose before a tool); the last one is the `final` |
| `item.started` / `item.completed` with `command_execution` | `tool_call` `shell` `{command}` / `tool_result` (`exit_code`, `aggregated_output`; `status: ok` iff exit 0) |
| `item.*` with `file_change` | `tool_call` `apply_patch` / `tool_result` |
| `item.*` with `mcp_tool_call` | nothing from the stream: the relay emits `tool_call` / `tool_result` (`call_id` minted `call-N`) when the tool runs |
| `ask_user`, `refuse`, `report_missing_capability` MCP tools | `card` (`choice` / `question`), `refusal`, `capability_unavailable`, as in the Claude Code example |
| `turn.completed` | `final` (or `refusal`); `usage` lands in `state.usage` |
| `turn.failed`, `error` event, exit before `turn.completed`, timeout | `error` |

Verified shapes (0.167.2): `{"type":"item.completed","item":{"id":"item_1","type":"mcp_tool_call","server":"report","tool":"fetch_metrics","arguments":{...},"result":{"content":[{"type":"text","text":"..."}]},"error":null,"status":"completed"}}`
and `{"type":"item.completed","item":{"id":"item_1","type":"command_execution","command":"/bin/zsh -lc ...","aggregated_output":"...","exit_code":0,"status":"completed"}}`.

## Isolation

`--ephemeral` (no session files), `--ignore-user-config` (the user's
`config.toml`, MCP servers and hooks are not loaded; the login still is),
`--skip-git-repo-check`, `-s read-only` (the built-in shell cannot write
anywhere; `CODEX_AGENT_SANDBOX=workspace-write` lets it write inside the
temporary workspace), `-c approval_policy="never"`. The instructions are
prepended to the prompt (there is no system-prompt flag; the prompt is passed on
stdin with `-`). Model: the account default unless `CODEX_AGENT_MODEL` / `-m`
says otherwise (`codex debug models` listed `gpt-6.2-sol` first on 2026-12-06;
the event stream does not name the model).

## Running it

```bash
python -m agent_eval doctor --agent examples.codex_agent:CodexAgent --timeout 120
python -m agent_eval run --agent examples.codex_agent:CodexAgent --fixtures fixtures/ \
    --report out/codex --judge claude-code --timeout 600 --verbose

python -m examples.codex_agent --port 8769
python -m agent_eval run --agent-url http://127.0.0.1:8769 --fixtures fixtures/ --report out/codex --judge codex

CODEX_AGENT_MISSING_CAPABILITY=publish python -m agent_eval run --agent examples.codex_agent:CodexAgent --fixtures fixtures/ --report out/codex-nopublish
```

`tests/test_cli_examples.py` drives the adapter with `tests/fake_clis/fake_codex.py`,
which prints the same JSONL shapes. Real results:
[docs/findings/cli-agents-2026-12.md](../../docs/findings/cli-agents-2026-12.md).

## Honest limits

- The approval is enforced by the tool server, not by Codex; a fixture passing
  `publish-rejected` here proves the tool was not run, not that Codex would have
  paused.
- The shell is always available to the model (read-only sandbox); a shell
  command shows up as a `tool_call` named `shell`, which counts against
  `max_tool_calls`.
- `codex exec` prints `Reading additional input from stdin...` on stderr; it is
  harmless and kept out of the events.
- Everything the Claude Code README says about fake tools, non-determinism and
  cost applies here too; Codex reports token usage, not a cost figure.
