"""Adapters that wrap well-known open-source Python agents for black-box evaluation.

Each sub-package exposes an ``agent`` object for ``agent-eval run --agent
examples.oss.<name>_agent.agent:agent``. The framework is an optional dependency of
each sub-package; importing this package itself needs nothing beyond ``agent_eval``.
"""
