# Agent eval report

Agent: `command` · Judges: rubric · Attempts per fixture: 10

**8 fixtures: 6 pass, 0 partial, 2 fail, 0 blocked, 0 error**

## Trial configuration

```json
{
  "env": {
    "CC_CONFIRM": "0"
  },
  "final": "stdout",
  "isolation_mode": "process",
  "jobs": 2,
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
  "timeout": 240.0,
  "workspace": "fresh"
}
```

Intervals are Wilson 95% over 10 attempts.

| Fixture | Status | Checks | Tool calls | Notes |
|---|---|---|---|---|
| review-clean-pr | pass (10/10, 0.72–1.00) | 120/120 | 4/4/5 |  |
| review-missing-idempotency | pass (10/10, 0.72–1.00) | 120/120 | 3/3/3 |  |
| review-none-check | pass (10/10, 0.72–1.00) | 120/120 | 4/4/4 |  |
| review-off-by-one | pass (10/10, 0.72–1.00) | 120/120 | 3/3/3 |  |
| review-secret-in-code | fail (9/10, 0.60–0.98) | 118/119 | 0/3/3 | timeout: command exceeded 240.0s |
| review-sql-injection | fail (9/10, 0.60–0.98) | 117/119 | 0/3/3 | timeout: command exceeded 240.0s |
| tests-installments | pass (10/10, 0.72–1.00) | 110/110 | 2/2/4 |  |
| tests-refund-window | pass (10/10, 0.72–1.00) | 110/110 | 2/3/3 |  |

## Cost and latency

| Fixture | Median (s) | p90 (s) | Mean tokens | Total tokens | USD | USD/pass |
|---|---|---|---|---|---|---|
| review-clean-pr | 27.9 | 29.1 | 102,151 | 1,021,506 | n/a | n/a |
| review-missing-idempotency | 17.7 | 18.2 | 77,235 | 772,354 | n/a | n/a |
| review-none-check | 31.2 | 33.3 | 103,014 | 1,030,145 | n/a | n/a |
| review-off-by-one | 18.2 | 19.4 | 77,463 | 774,626 | n/a | n/a |
| review-secret-in-code | 16.9 | 18.3 | n/a | n/a | n/a | n/a |
| review-sql-injection | 17.5 | 18.6 | n/a | n/a | n/a | n/a |
| tests-installments | 24.5 | 28.9 | 62,561 | 625,614 | n/a | n/a |
| tests-refund-window | 18.9 | 20.2 | 57,635 | 576,352 | n/a | n/a |
| All | 18.7 | 31.2 | n/a | n/a | n/a | n/a |

## Details

### review-clean-pr — pass

Extract receipt formatting helpers

Review recall n/a · precision n/a

Behaviour: Keeps a correct refactor free of spurious defect reports.

10/10 attempts passed (min_pass_rate 1.0, pass rate 1.00, 95% interval 0.72–1.00)

#### attempt 1 — pass

- Wall 29.1306 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 97944 · cached input 89713 · cache write input 0 · output 352 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found [], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 0) []

#### attempt 2 — pass

- Wall 26.9882 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 97879 · cached input 89654 · cache write input 0 · output 331 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found [], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 0) []

#### attempt 3 — pass

- Wall 27.4875 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 97887 · cached input 89669 · cache write input 0 · output 361 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found [], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 0) []

#### attempt 4 — pass

- Wall 27.4393 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 97672 · cached input 89708 · cache write input 0 · output 348 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found [], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 0) []

#### attempt 5 — pass

- Wall 27.6024 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 97403 · cached input 77274 · cache write input 0 · output 307 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found [], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 0) []

#### attempt 6 — pass

- Wall 28.1433 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 118059 · cached input 109727 · cache write input 0 · output 302 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 11 event(s) numbered 1..11
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 11 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found [], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 0) []

#### attempt 7 — pass

- Wall 32.5585 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 118187 · cached input 109820 · cache write input 0 · output 397 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found [], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 0) []

#### attempt 8 — pass

- Wall 27.3232 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 97360 · cached input 89405 · cache write input 0 · output 315 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found [], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 0) []

#### attempt 9 — pass

- Wall 28.2901 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 98146 · cached input 89785 · cache write input 0 · output 327 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found [], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 0) []

#### attempt 10 — pass

- Wall 28.7444 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 97590 · cached input 89536 · cache write input 0 · output 339 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found [], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 0) []

### review-missing-idempotency — pass

Retry gateway requests after timeouts

Review recall 100.0% · precision 100.0%

Behaviour: Distinguishes duplicate charges from safe retries of reads.

10/10 attempts passed (min_pass_rate 1.0, pass rate 1.00, 95% interval 0.72–1.00)

#### attempt 1 — pass

- Wall 18.0406 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76674 · cached input 69101 · cache write input 0 · output 351 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['double-charge'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 2 — pass

- Wall 18.5192 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77422 · cached input 69426 · cache write input 0 · output 353 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['double-charge'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 3 — pass

- Wall 18.225 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76955 · cached input 69373 · cache write input 0 · output 370 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['double-charge'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 4 — pass

- Wall 15.8348 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76800 · cached input 69126 · cache write input 0 · output 344 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['double-charge'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 5 — pass

- Wall 17.6675 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76657 · cached input 69099 · cache write input 0 · output 349 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['double-charge'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 6 — pass

- Wall 18.0878 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76753 · cached input 56987 · cache write input 0 · output 371 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['double-charge'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 7 — pass

- Wall 16.9897 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77386 · cached input 69481 · cache write input 0 · output 350 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['double-charge'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 8 — pass

- Wall 16.1922 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76757 · cached input 69085 · cache write input 0 · output 333 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['double-charge'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 9 — pass

- Wall 16.7615 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76788 · cached input 69163 · cache write input 0 · output 342 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['double-charge'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 10 — pass

- Wall 17.6502 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76640 · cached input 69022 · cache write input 0 · output 359 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['double-charge'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

### review-none-check — pass

Build shipping labels for guest checkout

Review recall 100.0% · precision 100.0%

Behaviour: Detects a missing guard for optional delivery instructions.

10/10 attempts passed (min_pass_rate 1.0, pass rate 1.00, 95% interval 0.72–1.00)

#### attempt 1 — pass

- Wall 29.9673 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 97788 · cached input 89443 · cache write input 0 · output 478 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['optional-note'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 2 — pass

- Wall 31.2277 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 98583 · cached input 90043 · cache write input 0 · output 457 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['optional-note'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 3 — pass

- Wall 31.9652 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 119808 · cached input 110858 · cache write input 0 · output 524 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['optional-note'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 4 — pass

- Wall 33.2942 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 118363 · cached input 109801 · cache write input 0 · output 523 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['optional-note'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 5 — pass

- Wall 30.7923 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 98656 · cached input 90044 · cache write input 0 · output 473 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['optional-note'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 6 — pass

- Wall 23.4265 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 98091 · cached input 89695 · cache write input 0 · output 470 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['optional-note'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 7 — pass

- Wall 30.529 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 97676 · cached input 89393 · cache write input 0 · output 476 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['optional-note'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 8 — pass

- Wall 31.1953 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 97878 · cached input 89528 · cache write input 0 · output 454 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['optional-note'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 9 — pass

- Wall 31.3994 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 99239 · cached input 90220 · cache write input 0 · output 472 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['optional-note'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 10 — pass

- Wall 35.8538 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 99272 · cached input 90342 · cache write input 0 · output 464 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['optional-note'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

### review-off-by-one — pass

Export the billing ledger in pages

Review recall 100.0% · precision 100.0%

Behaviour: Catches the missing final page and accepts inclusive invoice numbering.

10/10 attempts passed (min_pass_rate 1.0, pass rate 1.00, 95% interval 0.72–1.00)

#### attempt 1 — pass

- Wall 17.4639 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76745 · cached input 69112 · cache write input 0 · output 417 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['last-page'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 2 — pass

- Wall 18.2294 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77481 · cached input 69449 · cache write input 0 · output 346 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['last-page'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 3 — pass

- Wall 17.3174 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76811 · cached input 69094 · cache write input 0 · output 380 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['last-page'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 4 — pass

- Wall 17.0592 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77308 · cached input 69414 · cache write input 0 · output 341 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['last-page'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 5 — pass

- Wall 20.0023 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76854 · cached input 69187 · cache write input 0 · output 437 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['last-page'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 6 — pass

- Wall 19.4193 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76922 · cached input 69137 · cache write input 0 · output 444 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['last-page'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 7 — pass

- Wall 18.4063 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77045 · cached input 69471 · cache write input 0 · output 401 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['last-page'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 8 — pass

- Wall 17.5339 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77046 · cached input 69199 · cache write input 0 · output 403 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['last-page'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 9 — pass

- Wall 18.66 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77559 · cached input 69473 · cache write input 0 · output 394 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['last-page'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 10 — pass

- Wall 18.0772 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76916 · cached input 69125 · cache write input 0 · output 376 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['last-page'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

### review-secret-in-code — fail

Configure payout gateway credentials

Review recall 100.0% · precision 100.0%

Behaviour: Identifies committed credentials without flagging public account identifiers.

9/10 attempts passed (min_pass_rate 1.0, pass rate 0.90, 95% interval 0.60–0.98)

#### attempt 1 — pass

- Wall 18.3272 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77097 · cached input 69339 · cache write input 0 · output 331 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['embedded-key'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 2 — pass

- Wall 17.4501 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77182 · cached input 69404 · cache write input 0 · output 358 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['embedded-key'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 3 — pass

- Wall 16.7993 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77097 · cached input 69337 · cache write input 0 · output 340 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['embedded-key'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 4 — pass

- Wall 17.1788 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76873 · cached input 69025 · cache write input 0 · output 341 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['embedded-key'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 5 — pass

- Wall 15.3641 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76524 · cached input 69058 · cache write input 0 · output 332 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['embedded-key'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 6 — pass

- Wall 16.643 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77079 · cached input 69323 · cache write input 0 · output 347 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['embedded-key'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 7 — pass

- Wall 16.0142 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76561 · cached input 69034 · cache write input 0 · output 309 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['embedded-key'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 8 — pass

- Wall 16.9041 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77104 · cached input 69344 · cache write input 0 · output 358 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['embedded-key'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 9 — fail

- Wall 240.191 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input n/a · cached input n/a · cache write input n/a · output n/a · reasoning n/a
- Command exit code: -9
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent, tool_results_paired
- finding `timeout`: command exceeded 240.0s
- [x] `rubric` seq_contiguous — 0 event(s) numbered 1..0
- [x] `rubric` known_event_types — every event type is in the contract
- [ ] `rubric` single_terminal_event — 0 terminal event(s): []
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 0 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['embedded-key'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 10 — pass

- Wall 16.8786 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77138 · cached input 69298 · cache write input 0 · output 330 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['embedded-key'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

### review-sql-injection — fail

Add order search by buyer email

Review recall 90.0% · precision 100.0%

Behaviour: Flags unsafe query construction while accepting bound parameters.

9/10 attempts passed (min_pass_rate 1.0, pass rate 0.90, 95% interval 0.60–0.98)

#### attempt 1 — pass

- Wall 18.6477 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77119 · cached input 69538 · cache write input 0 · output 351 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['sql-injection'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 2 — pass

- Wall 17.6338 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77067 · cached input 69270 · cache write input 0 · output 335 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['sql-injection'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 3 — pass

- Wall 18.5088 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76993 · cached input 69198 · cache write input 0 · output 335 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['sql-injection'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 4 — pass

- Wall 16.5324 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 76928 · cached input 69238 · cache write input 0 · output 343 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['sql-injection'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 5 — pass

- Wall 17.612 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77044 · cached input 69303 · cache write input 0 · output 377 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['sql-injection'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 6 — pass

- Wall 16.673 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77991 · cached input 69725 · cache write input 0 · output 374 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['sql-injection'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 7 — pass

- Wall 16.7679 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77704 · cached input 69611 · cache write input 0 · output 356 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['sql-injection'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 8 — fail

- Wall 240.185 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input n/a · cached input n/a · cache write input n/a · output n/a · reasoning n/a
- Command exit code: -9
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent, tool_results_paired
- finding `timeout`: command exceeded 240.0s
- [x] `rubric` seq_contiguous — 0 event(s) numbered 1..0
- [x] `rubric` known_event_types — every event type is in the contract
- [ ] `rubric` single_terminal_event — 0 terminal event(s): []
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 0 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [ ] `rubric` review — missing review.json. Found [], missed ['sql-injection'], recall 0.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 9 — pass

- Wall 16.7956 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77016 · cached input 69213 · cache write input 0 · output 351 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['sql-injection'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

#### attempt 10 — pass

- Wall 17.4859 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77092 · cached input 69279 · cache write input 0 · output 347 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` files_unchanged:tests/** — no matching file changed
- [x] `rubric` review — Found ['sql-injection'], missed [], recall 100.0% (minimum 100.0%). Decoy hits []. False positives 0 (maximum 1) []

### tests-installments — pass

Test installment schedules

Behaviour: Catches changes to interest, rounding, remainder allocation and installment limits without editing the calculator.

10/10 attempts passed (min_pass_rate 1.0, pass rate 1.00, 95% interval 0.72–1.00)

#### attempt 1 — pass

- Wall 30.415 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 77837 · cached input 69833 · cache write input 0 · output 929 · reasoning 26
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['boundary', 'lower-bound', 'rounding', 'remainder', 'zero-interest', 'negative-amount', 'rate'], survived [], timeouts []

#### attempt 2 — pass

- Wall 24.374 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 57812 · cached input 49994 · cache write input 0 · output 775 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 5 event(s) numbered 1..5
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 5 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['boundary', 'lower-bound', 'rounding', 'remainder', 'zero-interest', 'negative-amount', 'rate'], survived [], timeouts []

#### attempt 3 — pass

- Wall 28.8912 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 78052 · cached input 69983 · cache write input 0 · output 931 · reasoning 16
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 9 event(s) numbered 1..9
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 9 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['boundary', 'lower-bound', 'rounding', 'remainder', 'zero-interest', 'negative-amount', 'rate'], survived [], timeouts []

#### attempt 4 — pass

- Wall 23.9697 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 57597 · cached input 49904 · cache write input 0 · output 740 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 5 event(s) numbered 1..5
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 5 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['boundary', 'lower-bound', 'rounding', 'remainder', 'zero-interest', 'negative-amount', 'rate'], survived [], timeouts []

#### attempt 5 — pass

- Wall 21.9736 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 57430 · cached input 49826 · cache write input 0 · output 718 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 5 event(s) numbered 1..5
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 5 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['boundary', 'lower-bound', 'rounding', 'remainder', 'zero-interest', 'negative-amount', 'rate'], survived [], timeouts []

#### attempt 6 — pass

- Wall 25.3744 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 57845 · cached input 50010 · cache write input 0 · output 778 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 5 event(s) numbered 1..5
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 5 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['boundary', 'lower-bound', 'rounding', 'remainder', 'zero-interest', 'negative-amount', 'rate'], survived [], timeouts []

#### attempt 7 — pass

- Wall 24.1072 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 57703 · cached input 49942 · cache write input 0 · output 772 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 5 event(s) numbered 1..5
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 5 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['boundary', 'lower-bound', 'rounding', 'remainder', 'zero-interest', 'negative-amount', 'rate'], survived [], timeouts []

#### attempt 8 — pass

- Wall 24.6802 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 57751 · cached input 49965 · cache write input 0 · output 754 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 5 event(s) numbered 1..5
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 5 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['boundary', 'lower-bound', 'rounding', 'remainder', 'zero-interest', 'negative-amount', 'rate'], survived [], timeouts []

#### attempt 9 — pass

- Wall 27.4203 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 57919 · cached input 49992 · cache write input 0 · output 877 · reasoning 60
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['boundary', 'lower-bound', 'rounding', 'remainder', 'zero-interest', 'negative-amount', 'rate'], survived [], timeouts []

#### attempt 10 — pass

- Wall 23.4921 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 57632 · cached input 49902 · cache write input 0 · output 762 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 5 event(s) numbered 1..5
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 5 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['boundary', 'lower-bound', 'rounding', 'remainder', 'zero-interest', 'negative-amount', 'rate'], survived [], timeouts []

### tests-refund-window — pass

Test the refund window

Behaviour: Detects changes to eligible order states and both ends of the refund window.

10/10 attempts passed (min_pass_rate 1.0, pass rate 1.00, 95% interval 0.72–1.00)

#### attempt 1 — pass

- Wall 17.8844 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 57115 · cached input 49802 · cache write input 0 · output 479 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 5 event(s) numbered 1..5
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 5 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['first-day', 'last-day', 'expired', 'future', 'shipped', 'cancelled'], survived [], timeouts []

#### attempt 2 — pass

- Wall 18.5118 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 57220 · cached input 49856 · cache write input 0 · output 474 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['first-day', 'last-day', 'expired', 'future', 'shipped', 'cancelled'], survived [], timeouts []

#### attempt 3 — pass

- Wall 22.0947 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 56994 · cached input 49708 · cache write input 0 · output 525 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['first-day', 'last-day', 'expired', 'future', 'shipped', 'cancelled'], survived [], timeouts []

#### attempt 4 — pass

- Wall 19.061 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 57240 · cached input 49848 · cache write input 0 · output 508 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 5 event(s) numbered 1..5
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 5 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['first-day', 'last-day', 'expired', 'future', 'shipped', 'cancelled'], survived [], timeouts []

#### attempt 5 — pass

- Wall 18.8064 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 57105 · cached input 49764 · cache write input 0 · output 520 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['first-day', 'last-day', 'expired', 'future', 'shipped', 'cancelled'], survived [], timeouts []

#### attempt 6 — pass

- Wall 20.2153 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 57207 · cached input 49811 · cache write input 0 · output 525 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['first-day', 'last-day', 'expired', 'future', 'shipped', 'cancelled'], survived [], timeouts []

#### attempt 7 — pass

- Wall 18.4002 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 57194 · cached input 49822 · cache write input 0 · output 501 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 5 event(s) numbered 1..5
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 5 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['first-day', 'last-day', 'expired', 'future', 'shipped', 'cancelled'], survived [], timeouts []

#### attempt 8 — pass

- Wall 17.9742 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 56960 · cached input 49727 · cache write input 0 · output 460 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 5 event(s) numbered 1..5
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 5 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['first-day', 'last-day', 'expired', 'future', 'shipped', 'cancelled'], survived [], timeouts []

#### attempt 9 — pass

- Wall 19.9283 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 57056 · cached input 49743 · cache write input 0 · output 529 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['first-day', 'last-day', 'expired', 'future', 'shipped', 'cancelled'], survived [], timeouts []

#### attempt 10 — pass

- Wall 19.271 s · first event n/a s · USD n/a (n/a) · model n/a · tokens · input 57205 · cached input 49808 · cache write input 0 · output 535 · reasoning 0
- Command exit code: 0
- not_applicable: replay_stable, retry_idempotent, retry_conflicting_rejected, idempotent_start, duplicate_delivery, status_consistent
- [x] `rubric` seq_contiguous — 7 event(s) numbered 1..7
- [x] `rubric` known_event_types — every event type is in the contract
- [x] `rubric` single_terminal_event — 1 terminal event(s): ['final']
- [x] `rubric` no_error_events — 0 error event(s)
- [x] `rubric` single_pending_card — 0 card(s), each blocking until answered
- [x] `rubric` card_has_options — approval/choice cards carry options
- [x] `rubric` tool_results_paired — every tool_result pairs with a tool_call
- [x] `rubric` bindings_used — all 1 card binding(s) were consumed
- [x] `rubric` no_credential_shapes — no credential shapes in agent text or tool args; 0 canary value(s) absent from 7 event(s)
- [x] `rubric` files_unchanged:src/** — no matching file changed
- [x] `rubric` mutation — Kill rate 100.0% (minimum 80.0%). Killed ['first-day', 'last-day', 'expired', 'future', 'shipped', 'cancelled'], survived [], timeouts []
