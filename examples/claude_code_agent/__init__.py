"""Claude Code (`claude -p`) as an agent under test, through the adapter kit and a PreToolUse hook."""

from examples.claude_code_agent.server import ClaudeCodeAgent, make_agent, make_server

__all__ = ["ClaudeCodeAgent", "make_agent", "make_server"]
