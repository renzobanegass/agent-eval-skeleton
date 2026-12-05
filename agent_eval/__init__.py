"""agent-eval-skeleton: a black-box evaluation harness for LLM agents.

The public surface is small on purpose. Agent authors implement `Agent` and
`AgentRun` (or the HTTP contract in docs/http-contract.md and let `HttpAgent`
talk to it); suite authors call `load_fixtures`, `run_suite`, `build_report`
and `write_report`. Everything else is an implementation detail that may move.
"""

__version__ = "0.3.0"  # single source; pyproject.toml reads it (dynamic version)

from agent_eval.client import HttpAgent
from agent_eval.fixtures import Fixture, load_fixtures
from agent_eval.protocol import Agent, AgentError, AgentRun, CardNotPending
from agent_eval.report import build_report, write_report
from agent_eval.runner import RunOptions, run_suite

__all__ = [
    "Agent",
    "AgentError",
    "AgentRun",
    "CardNotPending",
    "Fixture",
    "HttpAgent",
    "RunOptions",
    "__version__",
    "build_report",
    "load_fixtures",
    "run_suite",
    "write_report",
]
