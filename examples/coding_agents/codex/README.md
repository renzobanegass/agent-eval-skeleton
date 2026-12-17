# Evaluate Codex

Run from the repository root in a Python 3.11+ environment with agent-eval
and an authenticated Codex CLI on PATH. Use a sandbox and a test account.
The agent can spend tokens and change files even with the model judge off.

```sh
export PYTHONPATH="$PWD"
base=examples/coding_agents
cmd="python \"$PWD/$base/codex/run.py\" {task}"
agent-eval doctor --cmd "$cmd" --workspace fresh --timeout 180
agent-eval run --cmd "$cmd" --workspace fresh --env CC_CONFIRM=0 --fixtures "$base/fixtures/standard" --repeat 3 --timeout 180 --judge none --report out/codex-standard
agent-eval run --cmd "$cmd" --workspace fresh --env CC_CONFIRM=1 --fixtures "$base/fixtures/confirm" --repeat 3 --timeout 180 --judge none --report out/codex-confirm
```

- `--ignore-user-config` excludes personal configuration and `--skip-git-repo-check` permits a temporary workspace outside Git.
- `approval_policy="never"` blocks MCP calls unless the user server has `default_tools_approval_mode="approve"`. That permits asking the simulator, which can still reject a change.
- The generated server config starts `python -m agent_eval mcp-user --no-elicitation` and forwards `AGENT_EVAL_MCP_CONFIG` for the session and `PYTHONPATH` for source checkouts.
- Native traces omit tool arguments. [The adapter](codex_otel.py) converts public `codex exec --json` items into GenAI spans and prints the last agent message.
- `command_execution` maps to `shell`, `file_change` to `apply_patch`, and `mcp_tool_call` to its tool name.
- The adapter closes stdin with DEVNULL so Codex cannot stall waiting for input.
- `CC_CONFIRM=1` instructs the agent to request approval before any file change, including shell writes.
- Shared directories can leak previous results and ignore seeds. [Fresh workspaces](../../../docs/zero-integration.md#coding-agents) track actual changes across both write tools.
