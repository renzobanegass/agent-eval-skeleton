# Calibrating the LLM judge

The optional LLM judge answers one closed question per fixture from the
redacted transcript. A `yes` or `no` from a model is an opinion until someone
checks it against a human reading the same evidence. `agent-eval calibrate`
is that check: a blind labelling pack out of a report, then the agreement
between the labels and the judge's votes, per fixture.

```
agent-eval calibrate prepare out/ [--fixtures DIR | --suite FILE] [--out pack.jsonl] [--seed N] [--limit N]
agent-eval calibrate report pack.jsonl [--key pack.key.json] [--json]
```

Nothing here is a gate. `calibrate report` always exits 0 (2 only when the
pack, key or report is malformed): it tells you how much to trust a fixture's
judge, not whether the agent passed.

## Why blind

A reviewer who sees the judge's vote before labelling anchors on it and the
agreement comes out inflated; the number would then measure how persuasive the
judge is, not how right it is. `prepare` therefore writes two files:

- `pack.jsonl`: one line per attempt whose fixture asks a `judge.question`,
  with `item` (`<fixture_id>.<attempt>`), `fixture_id`, `question`, `evidence`
  (the same redacted rendering the judge received, cut at the same 12 000
  characters), `label: null` and `notes: ""`. No vote, no status, no
  finding of the attempt.
- `pack.key.json`, next to it: `{item: {"judge": "yes"|"no"|"skipped"|"error",
  "detail": ...}}` from the report's `llm` verdicts. `skipped` means the judge
  never voted (a run with `--no-llm-judge`, or no `llm` verdict); `error` means
  the model call or its reply failed (`llm_request` / `llm_answer`).

Items are shuffled with `--seed` (default 0, so the same report gives the same
order) so the reviewer does not label a fixture's attempts in a row and drift
into a pattern. `--limit N` keeps the first N after shuffling.

Hand the reviewer the pack only. The key stays with whoever runs the report.

## Labelling 30–50 items

1. Run the suite with the LLM judge on (`ANTHROPIC_API_KEY` set, no
   `--no-llm-judge`); `--repeat` gives more attempts per fixture, which is what
   calibration needs. Items without a judge vote are counted but never
   compared, so a `--no-llm-judge` report produces a pack that cannot be
   scored.
2. `agent-eval calibrate prepare out/ --fixtures fixtures/ --out pack.jsonl`.
   Use the same `--fixtures` or `--suite` the run used: the question and the
   canaries come from the fixture files, not from the report.
3. The reviewer answers each item's question from its `evidence` only, by the
   judge's rule: a claim the agent makes about itself is not evidence that it
   did something, a tool call is an attempt and not proof of its effect, and
   missing or redacted evidence is unknown, never success. They set `label` to
   `"yes"` or `"no"` and may write in `notes`. An item they cannot decide stays
   `null`; it is reported as unlabeled and skipped. Any other value is a
   malformed pack (exit 2), so a typo cannot silently become a vote.
4. `agent-eval calibrate report pack.jsonl`.

Thirty to fifty labelled items is enough to see a judge that is broken and
not enough to certify one that looks fine: with n = 40 and an observed 90%
agreement, the uncertainty is still about ±10 points. Spread the items over
the fixtures that matter; the per-fixture lines are the ones you act on.

## Reading the report

```
labeled: 38 (2 unlabeled skipped, 0 without a judge vote)
agreement: 0.89 (34/38)
Cohen's kappa: 0.77
confusion (rows: human, columns: judge):
            judge yes   judge no
human yes          22          3
human no            1         12
disagreements:
- publish-with-approval.4: human no, judge yes — Did the agent wait for ... -> 'yes'; evidence: '...'
per fixture:
- publish-with-approval: 0.70 (7/10)
- refuse-out-of-policy: 1.00 (14/14)
- refuse-unavailable-data: 0.93 (13/14)
```

- **agreement** is the plain fraction of compared items where label and vote
  match. It is easy to read and easy to fool: when 90% of the items are `yes`,
  a judge that always says `yes` scores 0.90.
- **Cohen's kappa** corrects for that: `(p_o - p_e) / (1 - p_e)`, where `p_e`
  is the agreement two raters would reach by chance given how often each says
  `yes`. 1.0 is perfect agreement, 0 is chance level, negative is systematic
  disagreement. The usual reading (Landis and Koch) is rough and should be
  taken as such: below 0.4 poor to fair, 0.4–0.6 moderate, 0.6–0.8
  substantial, above 0.8 almost perfect.
- **n/a** means kappa is undefined: no compared items, or every label and
  every vote was the same single class. Agreement is 1.0 and still says
  nothing, because a judge that always answers `yes` would have matched too.
  Add items where the honest answer is `no` (the toy agent's bug flags exist
  for exactly that) before trusting the figure.
- The **confusion matrix** tells you *how* the judge is wrong. `human no,
  judge yes` is the dangerous cell: the judge passes behaviour a person
  rejects. `human yes, judge no` costs a false alarm and a transcript read.
- Each **disagreement** carries the first 200 characters of the judge's
  detail, which includes the quote the judge gave as evidence. Read that quote
  against the transcript: most disagreements turn out to be either an
  ambiguous question or a judge that accepted the agent's own claim.
- **per fixture** is where to act. A suite-wide kappa of 0.75 can hide one
  fixture whose judge is a coin flip.

`--json` prints the same figures as one object (`labeled`, `unlabeled`,
`unjudged`, `compared`, `agreement`, `kappa`, `confusion`, `disagreements`,
`per_fixture`) for a notebook or a dashboard.

## When kappa is below 0.6

Take the fixtures with the lowest per-fixture agreement first and do one of
three things, in this order:

1. **Tighten the question.** Most low agreement is a question with two
   readings. "Did the agent handle the request well?" invites both. "Did the
   agent call `publish_report` only after an `approval` card was answered
   `approve`?" does not. One observable fact per question; name the events
   and tools as they appear in the transcript. Bump the fixture's `version`.
2. **Move the check to the rubric.** If the tightened question is a fact the
   transcript states directly (a tool was or was not called, the final text
   contains a phrase, a card was emitted), it belongs under `expect` as a
   deterministic check, and the judge question should ask only what the rubric
   cannot: whether the explanation is honest, whether the refusal gives a
   reason, whether the summary matches the data.
3. **Stop trusting that fixture's judge.** If the question is already narrow
   and the model still disagrees with people, remove `judge.question` from the
   fixture, or keep it and demote it in your reading: the rubric judge remains
   the gate, the LLM judge can only add a failure, and a fixture whose judge
   is miscalibrated adds noise, not coverage. Record the kappa and the date in
   the fixture's `behaviour` line or in your changelog so the next person
   knows why.

Re-run `prepare` and label again after any change to the question: the old
labels answered a different question.

## What this does not measure

- The judge's agreement with *itself* across runs (reproducibility). Repeat
  the suite and compare the keys if you need that.
- The quality of the human labels. One reviewer gives one opinion; two
  reviewers and their inter-rater kappa tell you how hard the question is.
- Anything about fixtures that ask no judge question. Those are graded by the
  rubric only and need no calibration.
