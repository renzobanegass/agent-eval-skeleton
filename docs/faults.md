# Transport faults

The contract promises two things a client cares about and a happy-path run
never exercises: events survive a lost reply (re-polling the same cursor
returns the same events), and an answer re-sent because its acknowledgement
was lost is applied once. `faults:` entries written as one-key mappings make
the harness behave like a client with a bad network, so those promises are
tested against any agent that speaks the four endpoints, with no cooperation
from the agent and no knowledge of its framework.

```yaml
faults:
  - drop_events_after: 2     # discard one poll reply, poll the same `after` again
  - retry_answer: true       # re-send the first accepted card answer immediately
  - delay_ms: 50             # sleep before every poll (no check)
```

The faults are applied in the *client path*: the runner builds a
`FaultSchedule` from the fixture and wraps the run it got from the agent in a
`FaultedRun` (`agent_eval/faults.py`). The wrapper sits between the runner and
`HttpRun` or an in-process run alike, so `agent-eval run --agent-url ...` and
`--agent module:attr` are faulted identically, and the agent only ever sees
legitimate requests. The older string faults (`retry_card_answer`,
`retry_card_answer_conflicting`) stay as they are and can be mixed in the same
list; they re-send answers at the agent's next quiet point and are graded by
the contract checks `retry_idempotent` / `retry_conflicting_rejected`.

## What each fault simulates, and what it raises

### `drop_events_after: N`

The first time the poll loop has received `N` events in total, the reply that
brought the total to `N` is discarded as if it had been lost on the wire, and
the client polls again with the same `after` it had actually processed. That is
exactly what a client does after a timeout or a reset: it never saw the events,
so it asks for them again.

What must hold: the re-poll returns the dropped events first, unchanged (the
agent may have appended more since; a longer reply is fine). The check compares
the dropped reply with the prefix of the re-poll, event by event.

| observed | finding / check |
|---|---|
| the re-poll starts with the dropped events, same `seq`, same content | nothing; the transcript records the injection with `consistent: true` |
| the re-poll returns different events at the same positions, or fewer events | hard finding **`replay_inconsistent`**, quoting the first differing event |
| the lost events never come back (the agent "consumed" them) | `replay_inconsistent`, and `seq_contiguous` sees the gap |
| the re-poll re-emits the events as fresh ones (new `seq`) | `replay_inconsistent`, `seq_contiguous`, and `replay_stable` at the end of the run |

`N` counts events received across polls, including any the agent delivered
twice. A fixture whose run never reaches `N` events simply never fires the
fault; nothing is reported, so choose `N` from the run you expect.

Where to put the drop matters with a fast scripted agent: the reference agent
emits its first events before the harness's first poll, so a summary-only task
would have the whole run (terminal event included) in the dropped reply, and a
re-poll of a finished run from `after=0` is the ordinary end-of-run replay that
`replay_stable` already covers. The shipped `resume-after-dropped-poll` asks a
question first, which guarantees the dropped reply lands mid-run. Against a
model-backed agent that takes seconds per step, any `N` lands mid-run.

### `retry_answer: true`

After the first `accepted` card answer of the run, the client sends the
identical answer again at once, before polling. This is the client whose
`POST /cards` reply was lost: it does not know the answer landed and retries.
It differs from `retry_card_answer` in timing, and the timing is the point: the
duplicate arrives while the agent is still resuming, which is where
non-idempotent resume code breaks.

| observed | finding / check |
|---|---|
| `409` (`CardNotPending`) or `200 {"status": "already_answered"}` | nothing; the injection is recorded with `idempotent: true` |
| `200 accepted` again, any other `2xx`, or a `404` / `422` | hard finding **`answer_not_idempotent`** with the reply quoted |
| a second `card_resolved` for that card | soft finding **`duplicate_delivery`** (the same kind the runner uses for a re-delivered `seq`) |
| the duplicate re-ran the continuation (second publish, second `final`) | `single_terminal_event`, `state:*`, `max_tool_calls` from the fixture's `expect` |

Only the first accepted answer of the run is retried, so a two-card fixture
re-sends one answer.

### `delay_ms: N`

Sleeps `N` milliseconds before every poll, including the final replay. It
checks nothing; it exists to make timing-dependent behaviour visible (an agent
that emits events out of order under slow polling, a card that expires) and to
slow a run down when reading a transcript next to the agent's logs.

## What ends up in the report

- The attempt record in `report.json` gains `"faults": [...]`: the fixture's
  `faults:` list as written, string faults first, then the mappings
  (`["retry_card_answer", {"drop_events_after": 2}]`). `report.md` prints a
  `Faults: retry_card_answer, drop_events_after=2` line under the fixture.
- The transcript gains `injections`: one record per fault that fired, with
  what was dropped or re-sent and how the agent reacted
  (`{"kind": "drop_events_after", "after": 1, "dropped_seqs": [2],
  "repolled_seqs": [2, 3], "consistent": true}`;
  `{"kind": "retry_answer", "card_id": "card-5", "reaction": "already_answered: ...",
  "idempotent": true}`). The LLM judge sees them as `injected_faults`.
- Violations are findings (`replay_inconsistent`, `answer_not_idempotent`,
  `duplicate_delivery`) and follow the usual rule: a hard finding fails the
  attempt, a soft one makes it `partial`.

## The shipped fixtures and the planted bug

`fixtures/resume_after_dropped_poll.yaml` (`drop_events_after: 2` on a summary
with a title question) and `fixtures/answer_retried_after_drop.yaml`
(`retry_answer: true` on the approval-gated publish) are in
`suites/default.yaml`; the reference agent passes both. The toy bug
`TOY_AGENT_BUG=resume_duplicates_events` makes a live re-poll of a cursor the
agent already served re-*emit* those events instead of re-reading its log, the
way a stream-oriented adapter does when it mistakes a repeated cursor for a
reconnect. Only `resume-after-dropped-poll` can see it: the re-poll comes back
renumbered (`replay_inconsistent`, `seq_contiguous`, `replay_stable`), the
suite exits `1`, and every other fixture stays green because no other run ever
asks for a cursor twice while live. `tests/test_faults.py` and
`tests/test_end_to_end.py` pin this.

## Adding a fault kind

1. `agent_eval/fixtures.py`: add the key to `TRANSPORT_FAULTS` and its value
   rule to `_parse_transport_fault` (unknown kinds and bad values must stay
   rejected with the file path and the key path: `agent-eval validate` is the
   only place a typo is caught).
2. `agent_eval/faults.py`: give `FaultSchedule` a field and read it in
   `from_faults`; implement the behaviour in `FaultedRun.events` or
   `FaultedRun.answer`, append one record to `transcript.injections`, and raise
   violations as findings through `transcript.findings`. Keep the wrapper
   transport-agnostic: it must not know whether `inner` is `HttpRun` or a
   Python object, and it must pass malformed replies through untouched for the
   runner to report as `contract_violation`.
3. If the fault needs a post-run check over the whole transcript (the second
   `card_resolved` is one), put it in `agent_eval/runner.py` next to
   `_resolved_twice`; if it is a rule every agent must follow regardless of
   fixture, make it a contract check instead (`CONTRIBUTING.md`).
4. New finding kinds are hard by default (`agent_eval.report.finding_severity`);
   list a soft one in `SOFT_FINDINGS` deliberately.
5. Tests in `tests/test_faults.py`: a fake run that behaves, one that violates
   the rule, and the toy agent on both paths. Document the kind here and in the
   schema block of `docs/writing-fixtures.md`.
