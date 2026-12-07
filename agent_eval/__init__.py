"""agent-eval-skeleton: a black-box evaluation harness for LLM agents.

The public surface is small on purpose. Agent authors implement `Agent` and
`AgentRun` (or subclass `InMemoryRun` from the adapter kit and put it behind
`serve_http`, or speak the HTTP contract in docs/http-contract.md and let
`HttpAgent` talk to it), then run `run_doctor` against it; suite authors call
`load_fixtures`, `run_suite`, `build_report` and `write_report`. Everything
else is an implementation detail that may move.
"""

__version__ = "0.5.0"  # single source; pyproject.toml reads it (dynamic version)

from agent_eval.adapters import InMemoryAgent, InMemoryRun, serve_http
from agent_eval.client import HttpAgent
from agent_eval.contract import contract_checks
from agent_eval.doctor import run_doctor
from agent_eval.fixtures import Fixture, load_fixtures
from agent_eval.protocol import Agent, AgentError, AgentRun, CardNotFound, CardNotPending, InvalidChoice
from agent_eval.report import build_report, write_report
from agent_eval.runner import RunOptions, run_suite

__all__ = [
    "Agent",
    "AgentError",
    "AgentRun",
    "CardNotFound",
    "CardNotPending",
    "Fixture",
    "HttpAgent",
    "InMemoryAgent",
    "InMemoryRun",
    "InvalidChoice",
    "RunOptions",
    "__version__",
    "build_report",
    "contract_checks",
    "load_fixtures",
    "run_doctor",
    "run_suite",
    "serve_http",
    "write_report",
]
