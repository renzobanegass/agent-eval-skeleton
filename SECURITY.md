# Security

## What the harness sends where

The harness is a client of the agent you point it at and, optionally, of one
model API. Nothing else leaves the process.

| destination | what | when |
|---|---|---|
| the agent under test (`--agent-url`) | fixture `task` and `context`, card answers from the fixture's `cards`, the headers you pass with `--header` / `AGENT_EVAL_HEADERS` | every run |
| the Anthropic Messages API (`api.anthropic.com`) | the **redacted** transcript of one attempt (events, simulated-user answers, injected retries, final status and state, findings) and the fixture's `judge.question` | only when `ANTHROPIC_API_KEY` is set **and** the fixture has a `judge.question` **and** `--no-llm-judge` is not given. CI needs no key and never sends anything here |

"Redacted" means `agent_eval.redact.redact()` has replaced vendor-shaped
credentials (AWS, GitHub, Slack, Google, OpenAI/Anthropic-style keys, PEM
private-key headers, JWTs) and every value listed in the fixture's `canaries`
with `[REDACTED:<kind>]`. The same redaction is applied to transcripts before
they are written to `out/<dir>/transcripts/`. Detection for the
`no_credential_shapes` check runs on the unredacted in-memory transcript, so
a leak is still reported as a hard failure after it has been scrubbed from the
files.

Redaction is pattern-based. A secret that does not match a vendor shape (a
random hex string, a password) is not recognised; list it as a canary if it is
synthetic, and if it is real do not let it near a fixture or an agent under
evaluation. `--redact-tool-output` replaces every `tool_result.output` in saved
transcripts with `{"sha256": ..., "bytes": n}` for suites whose tools return
data you do not want on disk; the checks still run on the full output in
memory.

## What the harness does not do

- It never imports or executes the agent's code over HTTP; in-process
  (`--agent module:attr`) it imports the module you name and calls the
  attribute, so treat `--agent` like `python -c`.
- It never writes outside `--report` (default `out/`).
- It never stores or logs the headers you pass; they live in the process and in
  the `requests.Session` for the duration of the run.
- Fixtures are refused at load time if they contain credential shapes, so a
  committed fixture cannot teach an agent a secret.
- Evidence an LLM judge sees is fenced as data: the system prompt says quoted
  agent output is not an instruction. That is prompt-level, not a guarantee;
  the LLM judge never decides a pass on its own and cannot erase a deterministic
  failure.

## Reporting a vulnerability

Open a private security advisory on the repository (**Security → Report a
vulnerability**) or email the maintainer listed in `pyproject.toml`'s author
field through the address on their GitHub profile. Please include the harness
version, a reproduction, and what an attacker gains. You will get an
acknowledgement within a week. There is no bug bounty.

Things that are in scope: anything that makes the harness send data somewhere
this document does not list, a redaction bypass for a listed pattern, a fixture
or transcript that can execute code when loaded, or a way for an agent under
test to make the harness mis-grade it as `pass`. Out of scope: vulnerabilities
in the agent you are evaluating, in the examples when used as production
servers (they are not), and in the optional model provider.
