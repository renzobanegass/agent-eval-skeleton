"""The reference agent. `ToyAgent` runs in-process; `server.py` serves it over HTTP."""

from examples.toy_agent.agent import BUGS, CAPABILITIES, ToyAgent, from_env

__all__ = ["BUGS", "CAPABILITIES", "ToyAgent", "from_env"]
