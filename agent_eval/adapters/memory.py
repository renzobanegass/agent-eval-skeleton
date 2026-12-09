"""In-memory run and agent base classes: the agent side of the protocol, done once.

Driving model: one thread per run. `InMemoryAgent.start()` creates the run and
starts a daemon thread that calls `run.run()`, which the subclass writes as plain
sequential code. Inside it, `self.emit(type, **fields)` appends an event to the
journal and `self.ask(kind, prompt, options)` emits a card and BLOCKS until the
harness answers it, returning the chosen option (or the free text of a
`question` card). A blocking `ask` was chosen over a state machine
(`step(answer)`) because agent frameworks are loops that call out to tools: a
blocking call drops straight into such a loop at the point where the framework
pauses for a human (an approval callback, a deferred tool, an interrupt), while
a state machine would make you invert the loop.

What the base class enforces so a subclass cannot get it wrong:

* `seq` contiguous from 1; `events(after)` returns copies, never the journal.
* One pending card at a time (`ask` while a card is pending is a programming
  error); `approval`/`choice` cards must carry options, `question` cards none.
* `answer()` semantics: pending + valid -> `accepted`; identical re-send ->
  `already_answered` echoing the original; different answer -> `CardNotPending`
  (409); choice outside the options -> `InvalidChoice` (422), card stays
  pending; unknown card -> `CardNotFound` (404).
* Closed status enum: `running` -> `waiting_for_user` while a card is pending
  -> `completed` / `refused` / `failed` from the terminal event; `terminal`
  flag derived from it; `identity` passed through from the agent.
* A `run()` that raises becomes an `error` event; one that returns without a
  terminal event gets an `error` event too, so the harness never waits on a
  run that silently stopped.
* `client_request_id` idempotency on `start()`: same id and body -> the same
  run; same id, different body -> `AgentError` with status 422.
* A pending card never holds up interpreter exit: `await_answer` wakes every
  `EXIT_POLL_SECONDS` and raises in the waiting thread once the main thread has
  finished, so a framework's non-daemon thread blocked on a card still unwinds.

Minimal subclass:

    class EchoRun(InMemoryRun):
        def run(self) -> None:
            if self.ask("approval", "Echo the task?", ["approve", "reject"]) == "approve":
                self.emit("final", text=self.task)
            else:
                self.emit("refusal", text="Nothing echoed.")

    agent = InMemoryAgent(lambda task, context: EchoRun(task, context))
"""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from agent_eval.protocol import (
    CARD_KINDS,
    PROTOCOL_VERSION,
    RUN_STATUSES,
    STATUS_FOR_TERMINAL,
    TERMINAL_STATUSES,
    AgentError,
    CardNotFound,
    CardNotPending,
    InvalidChoice,
)

#: How often a thread blocked on a card checks that the interpreter is still running.
EXIT_POLL_SECONDS = 0.5

#: Set when the interpreter starts shutting down; every pending card is released then.
_SHUTTING_DOWN = threading.Event()
_SHUTDOWN_HOOK_LOCK = threading.Lock()
_SHUTDOWN_HOOK_INSTALLED = False


def _release_pending_cards_on_shutdown() -> None:
    """Install (once) a shutdown hook that wakes every thread blocked on a card.

    `threading._shutdown` runs the registered hooks newest first, before it joins
    non-daemon threads, and `concurrent.futures` registers its own hook (which joins
    every worker thread) at import time. Registering ours later means it runs first,
    so a framework that runs the agent loop inside a `ThreadPoolExecutor` cannot keep
    the interpreter alive on an unanswered card. The private `_register_atexit` is
    what `concurrent.futures` itself uses; `atexit` would run too late.
    """
    global _SHUTDOWN_HOOK_INSTALLED
    with _SHUTDOWN_HOOK_LOCK:
        if _SHUTDOWN_HOOK_INSTALLED:
            return
        register = getattr(threading, "_register_atexit", None)
        if register is not None:
            # `concurrent.futures.thread` registers its worker-joining hook when it is
            # first imported, which can be lazily, later than this call; import it now so
            # ours is registered after it and therefore runs before it.
            import concurrent.futures.thread  # noqa: F401

            register(_SHUTTING_DOWN.set)
        _SHUTDOWN_HOOK_INSTALLED = True


@dataclass
class _Card:
    kind: str
    options: list[str] | None
    answer: str | None = None


class InMemoryRun:
    """Base class for one run. Subclasses implement `run()` using `emit` and `ask`."""

    def __init__(self, task: str, context: dict[str, Any], *, run_id: str | None = None) -> None:
        """Create the run; `run_id` defaults to a random id."""
        self.run_id = run_id or uuid.uuid4().hex[:12]
        self.task = task
        self.context = context
        self.public_state: dict[str, Any] = {}  # what GET /runs/{id}.state returns
        self.identity: dict[str, str] = {}  # set by InMemoryAgent; appears in state()
        self._events: list[dict[str, Any]] = []
        self._status = "running"
        self._cards: dict[str, _Card] = {}
        self._pending: str | None = None
        self._lock = threading.RLock()
        self._answered = threading.Condition(self._lock)
        self._thread: threading.Thread | None = None
        _release_pending_cards_on_shutdown()

    # -- for the subclass -------------------------------------------------------

    def run(self) -> None:
        """The agent's work. Emit events, ask cards, end with exactly one final/refusal."""
        raise NotImplementedError

    def emit(self, type_: str, **fields: Any) -> int:
        """Append an event and return its seq. Terminal events set the run status."""
        with self._lock:
            seq = len(self._events) + 1
            self._events.append({"seq": seq, "type": type_, **fields})
            if type_ in STATUS_FOR_TERMINAL:
                self._status = STATUS_FOR_TERMINAL[type_]
            elif type_ == "error":
                self._status = "failed"
            return seq

    def ask(self, kind: str, prompt: str, options: Sequence[str] | None = None) -> str:
        """Emit a card and block until the harness answers it; return the answer."""
        return self.await_answer(self.post_card(kind, prompt, options))

    def post_card(self, kind: str, prompt: str, options: Sequence[str] | None = None) -> str:
        """The first half of `ask`: emit the card, mark the run waiting, return the card id."""
        if kind not in CARD_KINDS:
            raise ValueError(f"card kind must be one of {CARD_KINDS}, got {kind!r}")
        if kind == "question" and options:
            raise ValueError("question cards take free text; do not pass options")
        if kind != "question" and not options:
            raise ValueError(f"{kind} cards need at least one option")
        with self._lock:
            if self._pending is not None:
                raise RuntimeError(f"card {self._pending} is still pending; one card at a time")
            card_id = f"card-{len(self._events) + 1}"
            fields: dict[str, Any] = {"card_id": card_id, "kind": kind, "prompt": prompt}
            if options is not None:
                fields["options"] = list(options)
            self._cards[card_id] = _Card(kind, list(options) if options else None)
            self._pending = card_id
            self._status = "waiting_for_user"
            self.emit("card", **fields)
            return card_id

    def await_answer(self, card_id: str) -> str:
        """The second half of `ask`: block until `card_id` is answered, return the answer.

        The wait never outlives the interpreter. A framework may run the agent loop on a
        non-daemon thread of its own (a thread pool, an event loop thread); if the process
        exits while a card is pending, that thread would otherwise block the exit for ever.
        Once the main thread has finished, a pending card raises `RuntimeError` in the
        waiting thread instead, and the run unwinds.
        """
        with self._answered:
            card = self._cards[card_id]
            while card.answer is None:
                self._answered.wait(timeout=EXIT_POLL_SECONDS)
                if card.answer is None and (
                    _SHUTTING_DOWN.is_set() or not threading.main_thread().is_alive()
                ):
                    raise RuntimeError(f"card {card_id!r} was still pending when the interpreter exited")
            return card.answer

    @property
    def status(self) -> str:
        """The run status, one of RUN_STATUSES; assigning validates it."""
        return self._status

    @status.setter
    def status(self, value: str) -> None:
        if value not in RUN_STATUSES:
            raise ValueError(f"status must be one of {RUN_STATUSES}, got {value!r}")
        with self._lock:
            self._status = value

    @property
    def done(self) -> bool:
        """True once the status is terminal."""
        return self._status in TERMINAL_STATUSES

    @property
    def last_seq(self) -> int:
        """The seq of the most recent event (0 before any)."""
        with self._lock:
            return len(self._events)

    def launch(self) -> None:
        """Run `run()` on a daemon thread; the thread owns every event the subclass emits."""
        if self._thread is not None:
            raise RuntimeError("run already launched")
        self._thread = threading.Thread(target=self._guarded_run, name=f"run-{self.run_id}", daemon=True)
        self._thread.start()

    def _guarded_run(self) -> None:
        try:
            self.run()
        except Exception as exc:  # noqa: BLE001 - the agent's failure is reported as an event
            self.emit("error", message=f"{type(exc).__name__}: {exc}")
        finally:
            if not self.done:
                self.emit("error", message="run() returned without a terminal event")

    # -- AgentRun protocol -------------------------------------------------------

    def events(self, after: int) -> tuple[list[dict[str, Any]], bool]:
        """Events with seq > after (copies) and whether the run is done."""
        with self._lock:
            return [dict(e) for e in self._events if e["seq"] > after], self.done

    def answer(self, card_id: str, choice: str) -> dict[str, Any]:
        """Answer a card with the contract's accepted / already_answered / 409 / 422 / 404 semantics."""
        with self._answered:
            card = self._cards.get(card_id)
            if card is None:
                raise CardNotFound(f"card {card_id!r} was never emitted by run {self.run_id}", status=404)
            if card.answer is not None:
                if choice == card.answer:
                    return {"status": "already_answered", "choice": card.answer}
                raise CardNotPending(
                    f"card {card_id!r} was already answered with {card.answer!r}", status=409
                )
            if card.options is not None and choice not in card.options:
                raise InvalidChoice(f"choice {choice!r} is not one of {card.options}", status=422)
            card.answer = choice
            self._pending = None
            self._status = "running"
            self._answered.notify_all()
            return {"status": "accepted"}

    def state(self) -> dict[str, Any]:
        """The run snapshot: status, public state, terminal flag and identity when set."""
        with self._lock:
            body: dict[str, Any] = {
                "status": self._status,
                "state": dict(self.public_state),
                "terminal": self.done,
            }
            if self.identity:
                body["identity"] = dict(self.identity)
            return body


def _digest(task: str, context: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps({"task": task, "context": context}, sort_keys=True, default=str).encode()
    ).hexdigest()


class InMemoryAgent:
    """Implements `Agent` (plus `health`) over a run factory; keeps every run by id."""

    def __init__(
        self,
        run_factory: Callable[[str, dict[str, Any]], InMemoryRun],
        *,
        identity: dict[str, str] | None = None,
    ) -> None:
        """Wrap a `(task, context) -> InMemoryRun` factory; `identity` is copied onto every run."""
        self._run_factory = run_factory
        self.identity = dict(identity or {})
        self.runs: dict[str, InMemoryRun] = {}
        self._requests: dict[str, tuple[str, str]] = {}  # client_request_id -> (body digest, run_id)
        self._lock = threading.Lock()

    def start(
        self, task: str, context: dict[str, Any], *, client_request_id: str | None = None
    ) -> InMemoryRun:
        """Start a run (idempotent by `client_request_id`) and launch its thread."""
        with self._lock:
            digest = _digest(task, context)
            if client_request_id is not None and client_request_id in self._requests:
                known_digest, run_id = self._requests[client_request_id]
                if known_digest != digest:
                    raise AgentError(
                        f"client_request_id {client_request_id!r} was already used with a different body",
                        status=422,
                    )
                return self.runs[run_id]
            run = self._run_factory(task, context)
            run.identity = dict(self.identity)
            self.runs[run.run_id] = run
            if client_request_id is not None:
                self._requests[client_request_id] = (digest, run.run_id)
        run.launch()
        return run

    def get(self, run_id: str) -> InMemoryRun | None:
        """The run with this id, or None."""
        with self._lock:
            return self.runs.get(run_id)

    def health(self) -> dict[str, Any]:
        """The /health body: ok, protocol version and identity when set."""
        body: dict[str, Any] = {"ok": True, "protocol": PROTOCOL_VERSION}
        if self.identity:
            body["identity"] = dict(self.identity)
        return body
