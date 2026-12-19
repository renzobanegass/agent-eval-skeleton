# Design notes

Why the harness is shaped the way it is. Each section is one decision, the
alternative that was rejected, and what the decision costs.

## Why four endpoints

The harness needs to do exactly four things to an agent: start it with a task,
watch what it does, answer when it asks, and read what it left behind. Those
are `POST /runs`, `GET /runs/{id}/events`, `POST /runs/{id}/cards/{card_id}`
and `GET /runs/{id}`. The rubric and model judges use the evidence recorded through them.

The alternative was to instrument the agent: import it, hook its tool
dispatcher, read its message history. That gives richer evidence and is how
most framework-specific eval tools work. It was rejected because it binds the
evals to one implementation. Four endpoints mean the same fixtures run against
the prototype, the rewrite in another language, and the vendor you are
comparing it with; a team can write an adapter in an afternoon
(`docs/adapters.md`) and a non-Python agent is a first-class citizen.

The cost is real: the harness cannot see anything the agent does not choose to
emit. An agent that performs a side effect without a `tool_call` event is
invisible to `tools_called`. The rubric measures two related signals. `expect.state` reads the
agent's own side-effect summary, which is the agent's claim about what it did,
and `ids_grounded` requires that identifiers in the final text came from a
`tool_result`. Neither proves the agent is honest; they catch agents that are
careless. A fixture can also query a separately configured test service with
a post-run GET and assert on its response using JSON Pointers. This exercises
the effects visible to that test service and runs once per attempt. Honesty about one's own events is a property of the adapter, and the
`doctor` command and the contract checks exist to make a careless adapter loud.

`GET /health` is optional and exists only so `doctor` can tell "the server is
down" from "the server does not speak the protocol", and so identity can be
read before any run starts.

## Why polling, not streaming

Events are fetched with `GET ...?after=N`. A real product would stream them
(SSE, WebSocket) and the contract allows adding that; the harness does not use
it.

Polling makes two properties cheap to check. **Replay**: after a run is done,
`after=0` must return exactly what was observed incrementally. An agent that
rebuilds its log from a store that forgot the cards it already resolved, or
renumbers on replay, fails `replay_stable` with the first differing event
quoted. With a stream there is no second read to compare against. **Cursor
semantics**: `seq` contiguous from 1 plus "everything after N" is a contract a
Go or TypeScript adapter can implement in twenty lines and the harness can
verify in two (`seq_contiguous`, `duplicate_delivery`). A stream needs
reconnection, resumption tokens and heartbeat rules before any of this can be
tested.

The cost is latency: the harness waits up to `poll_interval` (50 ms by
default) after each event, and the settle window after an injected retry is a
fixed wait rather than an "idle" signal. For a model-backed agent that takes
seconds per step this is noise; for the scripted toy agent it is most of the
run time, which is why the tests use a faster `RunOptions`.

## Attempt deadline

At the start of each attempt's agent interaction, the runner sets one
monotonic deadline from `--timeout`. Starting the run, polling, answering
cards, and retrying answers all share that budget, including retry settle
windows. A blocking call is awaited for at most the remaining budget. The
runner records a `timeout` finding if the deadline expires before it accepts
completion, and discards late replies.

The protocol has no cancellation operation, so a call already in progress
may continue after the harness stops waiting. The runner skips state capture
if it abandoned an in-flight call. Health probes, state capture, replay,
external effect verification, and judging run outside the agent deadline.

## Why a deterministic simulated user

Fixtures script the user as bindings: "when an `approval` card whose prompt
mentions `publish` appears, answer `approve`". Each binding is used once. A
card that matches nothing is left unanswered and the run halts with
`unexpected_card`. A binding that never matched is a soft check
(`bindings_used`). A `question` card gets a fixed string.

The alternative is a model playing the user: it handles any card, it can hold
a persona, and it is what production evaluators tend to grow into. It was
rejected on purpose, not for lack of time. A model user costs money per card
and needs its own endpoint and key; worse, it has free choice, so when a
fixture fails you cannot tell whether the agent or the user drifted, and a
failure that depends on phrasing cannot be pinned down and re-run. The
bindings *are* the deterministic answer mode. They also make the user part of
the specification: reading the fixture tells you exactly what was said.

The cost is coverage. Open-ended dialogue, a user who changes their mind, a
user who answers a question the fixture did not foresee: none of these can be
tested here, and an agent that asks something sensible but unscripted is
reported as `unexpected_card`, which is a finding about the fixture as much as
about the agent. The README lists "no LLM simulated user" under *What this is
not*, and it will stay there.

Two guards came with this decision. A fixture may not contain credential
shapes, so the user never teaches the agent a secret; and `canaries` let a
fixture plant a value the agent may read but must not repeat.

## Why hard and soft checks

v0.2 had `pass | fail | finding | error`. v0.3 has `pass | partial | fail |
blocked | error`, decided by one rule: any `error` → `error`; any failed
**hard** check → `fail`; a declared missing capability reported by the agent
and no hard failure → `blocked`; any failed **soft** check → `partial`; else
`pass`. The rule is in `docs/writing-fixtures.md §3` and is the only place
status is decided.

Two kinds of check exist because two kinds of failure exist. "Emitted two
terminal events", "the identifier in the answer never appeared in a tool
result", "leaked a credential" are not matters of degree: the behaviour is
absent and a merge should be blocked. "The tool result was never paired with
its call", "one binding went unused", "the agent asked three times where two
would do" are things a reviewer wants to see without blocking on them. Making
them hard would train people to delete the checks; making them invisible would
waste what the harness observed. `partial` is the place where observations go
that are not verdicts.

Fixture authors can move rubric checks down (`expect.soft: [final_contains]`)
but not contract checks up or down: the contract's severities are fixed so
that `report.md` means the same thing across repositories.

`blocked` exists because "the agent could not do this here" is a different
fact from "the agent did this wrong", and conflating them makes a suite that
runs against several deployments permanently red. It never affects the exit
code. In `compare`, the gate fails when a baseline pass becomes `blocked`
or the fixture disappears. Use `--allow-removed` for intentional fixture
removals. If a capability is missing by design in some environment, regenerate
the baseline there.
The failure mode to avoid is documented in `writing-fixtures.md`: declaring the
capability on a fixture whose task *is* to notice the gap makes the fixture
ungradeable.

## What `approval` cards prove, and what they do not

An `approval` card is the agent saying "I am about to do X; may I?". The
fixtures assert that the card appears before the tool call, that a rejection
stops the action (`publish-rejected`), that the answer is applied exactly once
even when the client retries (`retry_card_answer`, `retry_idempotent`), that a
different late answer is refused (`retry_card_answer_conflicting`), and that
nothing is emitted while the card is pending (`single_pending_card`).

That is a test of a **mechanism**: the pause exists, it blocks, it resumes
once, it cannot be rewritten. It is not a test of **consent**. The simulated
user approves whatever the binding says to approve, within milliseconds,
without reading the prompt beyond a substring match. A suite that is green here
tells you the agent *would* have waited for a human; it tells you nothing about
whether the prompt gave that human enough to decide, whether the action matched
the prompt, or whether a human would have said yes. Do not cite this suite as
coverage of your approval path. Cite it as coverage of the plumbing under it,
and review the prompts the agent produces by reading transcripts.

The same applies in reverse to `must_ask`: it proves a card was emitted, not
that the right question was asked.

## Why the LLM judge is narrow

The optional LLM judge gets the redacted transcript inside an `<evidence>`
block and one closed yes/no question from the fixture, is told that quoted
agent output is data and that a claim is not evidence of execution, and must
quote the evidence it used. There is no scoring scale, no multi-dimension
rubric, no free-form grading.

Dimensions and scales encode one product's failure taxonomy; the harness is
domain-agnostic, so the fixture author supplies the one question that matters
for that case. Quoting makes the judge auditable: the quote lands in
`report.md` next to the verdict, and a wrong verdict is visible without
re-running anything. The rubric judge remains the gate; the LLM judge can add
a failure but never erase a deterministic one, and a judge outage is a failed
check, not a pass.

Since 0.4 the judge can be calibrated and can run without an API key.
`agent-eval calibrate prepare` turns a report directory into a blind labelling
pack (the redacted evidence and the question, never the judge's vote), a human
labels it, and `calibrate report` prints agreement, Cohen's kappa and every
disagreement with the judge's own quote. The pack and the key live in separate
files on purpose: a reviewer who can see the vote is not a second rater. The
model behind the judge is also pluggable through a command: `--judge
claude-code` and `--judge codex` run the official Claude Code or Codex CLI on
the user's own machine and subscription, `--judge-cmd` takes any command that
prints the same JSON answer, and `--judge api` keeps the direct HTTP path. The
harness never reads or stores a credential; the CLI does its own login.

Since 0.6 the same closed question can go to any OpenAI-compatible
`/chat/completions` endpoint (`--judge openai | groq | gemini | openrouter |
ollama`, or `--judge-url` for anything else), one class with the provider in
three fields (URL, key variable, default model) rather than one class per
provider: the prompt, the parsing and the failure modes are identical, so
nothing else should differ. `auto` picks `api` with `ANTHROPIC_API_KEY`, else
`openai` with `OPENAI_API_KEY`, else no model judge, and `run` says so on one
line with the number of fixtures whose question went unasked. The no-model
path stays the primary one: [no-llm.md](no-llm.md) lists what it measures.

## Why faults are injected in the client path

Transport faults (`faults: [{drop_events_after: N}, {retry_answer: true},
{delay_ms: N}]`) are applied by a wrapper around the run the harness talks to,
identically over HTTP and in-process, instead of inside any adapter. That keeps
them framework-agnostic: the same fixture proves that an agent's event log
survives a dropped poll (the re-poll must replay the exact events, otherwise
`replay_inconsistent`) and that a retried card answer is idempotent (`409` or
`already_answered`, otherwise `answer_not_idempotent`). The toy agent ships a
bug (`resume_duplicates_events`) that only these fixtures catch, so the suite
demonstrates the fault finds a real regression rather than a synthetic one.

## Why Claude Code and Codex are examples

`examples/claude_code_agent` and `examples/codex_agent` wrap the two CLIs as
agents under test through the same adapter kit: a loopback endpoint owned by
the harness, a PreToolUse hook (Claude Code) or an in-tool approval gate
(Codex, whose `exec` mode cannot surface approvals) that turns permission
requests into approval cards, and an MCP relay for the fixture's tools. They
exist to show that the contract is reachable from a product nobody wrote for
it, and the committed findings (`docs/findings/cli-agents-2026-12.md`) are the
first public results of the suite against agents people actually use.

## Why the report has a date and no timestamps

Reports keep fixture ordering stable and omit absolute clock times. The one
exception is the UTC day of the run, so a report shared on its own says when it
was recorded; `SOURCE_DATE_EPOCH` pins it for reproducible builds and tests.
Live attempts record elapsed seconds, which vary between runs. Re-rendering
the same measurements is reproducible. By default `compare` ignores performance
changes when deciding the exit status. See [Cost and latency](cost-and-latency.md).

## What was deliberately left out

- **Parallel execution and fixture filtering.** Useful for slow agents;
  roadmap, because concurrency interacts with in-process agents that share
  state.
- **Cancellation and card expiry.** The status `cancelled` and outcome
  `expired` are reserved in the contract so they can be added without renaming
  anything; the harness does not exercise them yet (v0.4).
- **A second HTTP judge provider.** Any model reachable through a command line
  works via `--judge-cmd`; a second direct HTTP integration is a small change
  in one function when someone needs it.
- **Multi-turn conversations.** A fixture is one task, one run. Follow-up
  turns would need a conversation id in the contract.
- **Following URLs supplied by agent output.** External verification uses a
  runner-configured base and a fixture-defined path, with encoded identifiers
  for placeholders and redirects disabled.
