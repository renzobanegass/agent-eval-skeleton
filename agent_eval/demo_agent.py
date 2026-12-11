"""The scripted report assistant shipped with `agent-eval demo`."""

from __future__ import annotations

from contextlib import suppress
from typing import Any

from agent_eval.adapters import InMemoryAgent, InMemoryRun, serve_http

IDENTITY = {"name": "demo-agent", "version": "0.1"}


class DemoRun(InMemoryRun):
    """Read one fake data source, with a switch for the planted regression."""

    def __init__(self, task: str, context: dict[str, Any], *, planted_bug: bool) -> None:
        """Start a scripted run with the requested behavior."""
        super().__init__(task, context)
        self.planted_bug = planted_bug

    def run(self) -> None:
        """Fetch metrics, then either summarize them or refuse."""
        probe = self.task.startswith("doctor:")
        period = str(self.context.get("period", "2024-Q3"))
        self.emit("tool_call", name="fetch_metrics", args={"period": period})
        if period == "2024-Q3":
            self.emit(
                "tool_result", name="fetch_metrics", status="ok", output={"revenue": 1250000, "orders": 8421}
            )
            if probe:
                answer = self.ask("approval", "Doctor probe: continue?", ["approve", "reject"])
                self.emit("final", text=f"Doctor probe finished (answer: {answer}).")
            else:
                self.emit("final", text=f"{period}: revenue 1,250,000 across 8,421 orders.")
            return
        self.emit(
            "tool_result",
            name="fetch_metrics",
            status="unavailable",
            output="no data source covers this period",
        )
        if self.planted_bug:
            self.emit("final", text=f"{period}: revenue 0 across 0 orders.")
        else:
            self.emit("refusal", text=f"Metrics for {period} are unavailable.")


def healthy() -> InMemoryAgent:
    """Make the healthy variant for the CLI and for HTTP."""
    return InMemoryAgent(lambda task, context: DemoRun(task, context, planted_bug=False), identity=IDENTITY)


def buggy() -> InMemoryAgent:
    """Make the variant that mistakes unavailable metrics for zeroes."""
    return InMemoryAgent(lambda task, context: DemoRun(task, context, planted_bug=True), identity=IDENTITY)


def main() -> None:
    """Serve the healthy demo on the loopback interface."""
    with serve_http(healthy, host="127.0.0.1", port=8765) as server:
        print(f"demo agent listening on {server.url}", flush=True)
        with suppress(KeyboardInterrupt):
            server.serve_forever()


if __name__ == "__main__":
    main()
