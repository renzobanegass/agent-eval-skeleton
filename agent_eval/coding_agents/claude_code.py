"""Launch headless Claude Code with an attempt-local scripted user."""

import json
import os
import secrets
import subprocess
import sys
from typing import Any

from agent_eval.coding_agents.telemetry import cli_version, export, usage_span
from agent_eval.usage import normalize


def result_usage(result: dict[str, Any]) -> dict[str, Any]:
    """Claude reports uncached input separately from cache reads and writes."""
    usage = result.get("usage")
    raw = dict(usage) if isinstance(usage, dict) else {}
    raw["cached_input_tokens"] = raw.get("cache_read_input_tokens")
    raw["cache_write_input_tokens"] = raw.get("cache_creation_input_tokens")
    raw["cost_usd"] = result.get("total_cost_usd")
    models = result.get("modelUsage")
    if isinstance(models, dict) and models:
        raw["model"] = next(iter(models)) if len(models) == 1 else None
    else:
        raw["model"] = result.get("model")
    data = normalize(raw)
    if "input_tokens" in data:
        data["input_tokens"] += data.get("cached_input_tokens", 0) + data.get("cache_write_input_tokens", 0)
    return data


def main(task: str) -> int:
    """Keep stdout as plain answer text and export the structured result separately."""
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
    process = subprocess.run(
        [
            "claude",
            "-p",
            task,
            "--output-format",
            "json",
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
        stdout=subprocess.PIPE,
        text=True,
        check=False,
    )
    try:
        result = json.loads(process.stdout)
    except ValueError:
        result = None
    if isinstance(result, dict) and result.get("type") == "result":
        print(result.get("result", ""))
        if usage := result_usage(result):
            export(
                "claude-code",
                [usage_span(usage, secrets.token_hex(16), total=True)],
                name="Claude Code",
                version=cli_version("claude"),
            )
    else:
        print(process.stdout, end="")
    return process.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
