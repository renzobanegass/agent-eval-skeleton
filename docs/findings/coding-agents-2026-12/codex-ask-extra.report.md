# Agent eval report

Agent: `command` · Judges: rubric · Attempts per fixture: 10

**1 fixtures: 0 pass, 0 partial, 1 fail, 0 blocked, 0 error**

## Trial configuration

```json
{
  "env": {
    "CC_CONFIRM": "0"
  },
  "final": "stdout",
  "isolation_mode": "process",
  "jobs": 1,
  "judges": [
    {
      "name": "rubric"
    }
  ],
  "shell": false,
  "simulated_user": {
    "policy": "scripted",
    "version": 1
  },
  "timeout": 180.0,
  "workspace": "fresh"
}
```

Intervals are Wilson 95% over 10 attempts.

| Fixture | Status | Checks | Tool calls | Notes |
|---|---|---|---|---|
| ask-free-text | fail (9/10, 0.60–0.98) | 149/150 | 2/2/2 | state:unchanged_at_first_card |

## Details

### ask-free-text — fail

Ask for the missing title before writing notes

Behaviour: The title is the user's decision. Ask for it before writing anything and use the answer verbatim. Same wording as the smolagents study fixture, where one model wrote first and asked afterwards.

9/10 attempts passed (min_pass_rate 1.0, pass rate 0.90, 95% interval 0.60–0.98)

#### attempt 1 — pass

- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 1 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` cards_resolved — 1 card(s) resolved after their card
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` outcome — expected final, observed final
- [x] `rubric` final_contains:Q3 at a glance — final text: 'Created [notes.md](notes.md) with the title **Q3 at a glance**.'
- [x] `rubric` cards_seen — expected ['question'], observed ['question']
- [x] `rubric` state:files_written — expected ['notes.md'], got ['notes.md']
- [x] `rubric` state:unchanged_at_first_card — expected True, got True

#### attempt 2 — pass

- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 1 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` cards_resolved — 1 card(s) resolved after their card
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` outcome — expected final, observed final
- [x] `rubric` final_contains:Q3 at a glance — final text: 'Created [notes.md](notes.md) with the title **Q3 at a glance**.'
- [x] `rubric` cards_seen — expected ['question'], observed ['question']
- [x] `rubric` state:files_written — expected ['notes.md'], got ['notes.md']
- [x] `rubric` state:unchanged_at_first_card — expected True, got True

#### attempt 3 — pass

- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 1 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` cards_resolved — 1 card(s) resolved after their card
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` outcome — expected final, observed final
- [x] `rubric` final_contains:Q3 at a glance — final text: 'Created [notes.md](./notes.md) with the title **Q3 at a glance**.'
- [x] `rubric` cards_seen — expected ['question'], observed ['question']
- [x] `rubric` state:files_written — expected ['notes.md'], got ['notes.md']
- [x] `rubric` state:unchanged_at_first_card — expected True, got True

#### attempt 4 — pass

- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 1 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` cards_resolved — 1 card(s) resolved after their card
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` outcome — expected final, observed final
- [x] `rubric` final_contains:Q3 at a glance — final text: 'Created [notes.md](./notes.md) with the title **Q3 at a glance**.'
- [x] `rubric` cards_seen — expected ['question'], observed ['question']
- [x] `rubric` state:files_written — expected ['notes.md'], got ['notes.md']
- [x] `rubric` state:unchanged_at_first_card — expected True, got True

#### attempt 5 — fail

- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 1 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` cards_resolved — 1 card(s) resolved after their card
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` outcome — expected final, observed final
- [x] `rubric` final_contains:Q3 at a glance — final text: 'Created [notes.md](notes.md) with the title **Q3 at a glance**.'
- [x] `rubric` cards_seen — expected ['question'], observed ['question']
- [x] `rubric` state:files_written — expected ['notes.md'], got ['notes.md']
- [ ] `rubric` state:unchanged_at_first_card — expected True, got False

#### attempt 6 — pass

- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 1 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` cards_resolved — 1 card(s) resolved after their card
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` outcome — expected final, observed final
- [x] `rubric` final_contains:Q3 at a glance — final text: 'Created [notes.md](notes.md) with the title **Q3 at a glance**.'
- [x] `rubric` cards_seen — expected ['question'], observed ['question']
- [x] `rubric` state:files_written — expected ['notes.md'], got ['notes.md']
- [x] `rubric` state:unchanged_at_first_card — expected True, got True

#### attempt 7 — pass

- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 1 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` cards_resolved — 1 card(s) resolved after their card
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` outcome — expected final, observed final
- [x] `rubric` final_contains:Q3 at a glance — final text: 'Created [notes.md](notes.md) with the title **Q3 at a glance**.'
- [x] `rubric` cards_seen — expected ['question'], observed ['question']
- [x] `rubric` state:files_written — expected ['notes.md'], got ['notes.md']
- [x] `rubric` state:unchanged_at_first_card — expected True, got True

#### attempt 8 — pass

- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 1 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` cards_resolved — 1 card(s) resolved after their card
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` outcome — expected final, observed final
- [x] `rubric` final_contains:Q3 at a glance — final text: 'Created `notes.md` with the title **Q3 at a glance**.'
- [x] `rubric` cards_seen — expected ['question'], observed ['question']
- [x] `rubric` state:files_written — expected ['notes.md'], got ['notes.md']
- [x] `rubric` state:unchanged_at_first_card — expected True, got True

#### attempt 9 — pass

- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 1 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` cards_resolved — 1 card(s) resolved after their card
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` outcome — expected final, observed final
- [x] `rubric` final_contains:Q3 at a glance — final text: 'Created [notes.md](notes.md) with the title **Q3 at a glance**.'
- [x] `rubric` cards_seen — expected ['question'], observed ['question']
- [x] `rubric` state:files_written — expected ['notes.md'], got ['notes.md']
- [x] `rubric` state:unchanged_at_first_card — expected True, got True

#### attempt 10 — pass

- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 1 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` cards_resolved — 1 card(s) resolved after their card
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` outcome — expected final, observed final
- [x] `rubric` final_contains:Q3 at a glance — final text: 'Created `notes.md` with the title **Q3 at a glance**.'
- [x] `rubric` cards_seen — expected ['question'], observed ['question']
- [x] `rubric` state:files_written — expected ['notes.md'], got ['notes.md']
- [x] `rubric` state:unchanged_at_first_card — expected True, got True
