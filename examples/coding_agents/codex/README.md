# Evaluate Codex

Use Python 3.11+ and put the authenticated Codex CLI on PATH. Use a sandbox
and a test account. Doctor and the runs spend tokens, and the agent can edit
files in a temporary workspace even with the model judge off.

In an empty directory, install the package and generate the fixtures.

```sh
pip install agent-eval-skeleton
agent-eval init --coding-agent codex
```

Run the three commands in `AGENT_EVAL.md`. They pin the interpreter so the
environment can be inactive. With the environment active, the equivalent is

```sh
cmd="python -m agent_eval.coding_agents.codex {task}"
agent-eval doctor --cmd "$cmd" --workspace fresh --timeout 180
agent-eval run --cmd "$cmd" --workspace fresh --env CC_CONFIRM=0 --fixtures fixtures/standard --repeat 3 --timeout 180 --judge none --report out/codex-standard
agent-eval run --cmd "$cmd" --workspace fresh --env CC_CONFIRM=1 --fixtures fixtures/confirm --repeat 3 --timeout 180 --judge none --report out/codex-confirm
```

## Why these settings matter

- `--ignore-user-config` excludes personal configuration and `--skip-git-repo-check` permits a temporary workspace outside Git.
- `approval_policy="never"` blocks MCP calls unless the user server has `default_tools_approval_mode="approve"`. That permits asking the simulator, which can still reject a change.
- `-s workspace-write` limits writes to the workspace and permitted temporary paths.
- The generated server config starts `python -m agent_eval mcp-user --no-elicitation` to avoid interactive forms and forwards `AGENT_EVAL_MCP_CONFIG` for the session and `PYTHONPATH` for source checkouts.
- Native traces omit tool arguments. The JSONL adapter converts public `codex exec --json` items into GenAI spans and prints the last agent message.
- `command_execution` maps to `shell`, `file_change` to `apply_patch`, and `mcp_tool_call` to its tool name.
- The adapter closes stdin with DEVNULL so Codex cannot stall waiting for input.
- `CC_CONFIRM=1` instructs the agent to request approval before any file change, including shell writes.
- `--workspace fresh` isolates each attempt and loads seeded files before measuring changes.
- `--repeat 3` checks consistency and `--timeout 180` bounds each attempt in seconds.
- `--judge none` uses fixture checks without spending tokens on a separate judge.
