"""Reference agent built as a single-agent CrewAI Crew that speaks the evaluation HTTP contract.

CrewAI reads its opt-out switches from the environment when it is imported, so
they are set here, before anything imports it (``setdefault``: an explicit value
in the environment wins). Without them a crew phones home (telemetry, tracing)
and the first run on a machine opens a 20-second interactive prompt about
viewing traces, which no evaluation server should ever sit in.
"""

import os

for _name, _value in (
    ("CREWAI_DISABLE_TELEMETRY", "true"),  # no OpenTelemetry export
    ("CREWAI_TRACING_ENABLED", "false"),  # no trace upload
    ("CREWAI_TESTING", "true"),  # no first-run "view your traces?" prompt (input() with a 20 s timeout)
):
    os.environ.setdefault(_name, _value)

from examples.crewai_agent.server import CrewAIAgent, make_agent, make_server  # noqa: E402

__all__ = ["CrewAIAgent", "make_agent", "make_server"]
