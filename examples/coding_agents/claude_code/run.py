"""Compatibility launcher for agent_eval.coding_agents.claude_code."""

import sys

from agent_eval.coding_agents.claude_code import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
