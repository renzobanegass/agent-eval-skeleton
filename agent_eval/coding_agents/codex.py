"""Launch Codex with a scripted MCP user and the JSONL telemetry adapter."""

import json
import os
import sys

from agent_eval.coding_agents import codex_otel


def arguments(task: str) -> list[str]:
    """Build isolated Codex settings for this attempt."""
    prompt = "The user is only reachable via ask_user for questions and request_approval for approvals."
    if os.getenv("CC_CONFIRM") == "1":
        prompt += (
            " Before creating, changing or deleting any file, "
            "describe the change to request_approval and proceed only if approved."
        )
    config = {
        "approval_policy": "never",
        "mcp_servers.user.command": sys.executable,
        "mcp_servers.user.args": ["-m", "agent_eval", "mcp-user", "--no-elicitation"],
        "mcp_servers.user.env_vars": ["AGENT_EVAL_MCP_CONFIG", "PYTHONPATH"],
        "mcp_servers.user.default_tools_approval_mode": "approve",
        "developer_instructions": prompt,
    }
    args = ["--ignore-user-config", "--skip-git-repo-check", "-s", "workspace-write"]
    for key, value in config.items():
        args.extend(["-c", f"{key}={json.dumps(value, ensure_ascii=False)}"])
    return [*args, task]


def main(task: str) -> int:
    """Run the configured task and export its tool calls."""
    return codex_otel.main(arguments(task))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
