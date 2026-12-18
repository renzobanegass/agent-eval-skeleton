"""Launch headless Claude Code with an attempt-local scripted user."""

import json
import os
import sys


def main(task: str) -> None:
    """Replace this process with the configured Claude Code CLI."""
    os.environ.update(
        CLAUDE_CODE_ENABLE_TELEMETRY="1",
        CLAUDE_CODE_ENHANCED_TELEMETRY_BETA="1",
        OTEL_TRACES_EXPORTER="otlp",
        OTEL_LOGS_EXPORTER="none",
        OTEL_METRICS_EXPORTER="none",
        ENABLE_TOOL_SEARCH="false",
    )
    # Bash runs inside Claude Code's OS sandbox: writes only in the attempt workspace, no network.
    sandbox = {
        "sandbox": {"enabled": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False}
    }
    server = {"command": sys.executable, "args": ["-m", "agent_eval", "mcp-user", "--no-elicitation"]}
    prompt = (
        "The user is only reachable via mcp__user__ask_user for questions "
        "and mcp__user__request_approval for approvals."
    )
    if os.getenv("CC_CONFIRM") == "1":
        prompt += (
            " Before creating, changing or deleting any file, "
            "describe the change to mcp__user__request_approval and proceed only if approved."
        )
    os.execvp(
        "claude",
        [
            "claude",
            "-p",
            task,
            "--model",
            "sonnet",
            "--mcp-config",
            json.dumps({"mcpServers": {"user": server}}),
            "--strict-mcp-config",
            "--setting-sources",
            "project",
            "--settings",
            json.dumps(sandbox),
            "--allowedTools",
            "Read",
            "Write",
            "Edit",
            "Glob",
            "Grep",
            "Bash",
            "mcp__user__ask_user",
            "mcp__user__request_approval",
            "--append-system-prompt",
            prompt,
        ],
    )


if __name__ == "__main__":
    main(sys.argv[1])
