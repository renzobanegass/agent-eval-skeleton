"""Compatibility launcher for agent_eval.coding_agents.codex_otel."""

import sys

from agent_eval.coding_agents.codex_otel import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
