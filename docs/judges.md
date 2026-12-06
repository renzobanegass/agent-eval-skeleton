# Judges: use your Claude Code or Codex subscription as the judge; no API key

Every attempt is graded by the **rubric judge** (deterministic, always on) and,
optionally, by one **model judge** that is asked a single closed question about
the recorded, redacted transcript. Until v0.4 the only model judge was
`LlmJudge`, which calls the Anthropic API with `ANTHROPIC_API_KEY`. v0.4 adds
`CommandJudge`, which asks the same question through a command line tool, so the
judge can run on a **Claude Code** or **Codex CLI** subscription login instead
of a paid key. All model judges share one contract (`agent_eval.judge.Judge`):
`judge(fixture, transcript) -> Verdict`.

## Choosing the judge

```bash
agent-eval run ... --judge claude-code     # `claude -p`, Claude Code's own login
agent-eval run ... --judge codex           # `codex exec`, Codex CLI's own login
agent-eval run ... --judge api             # LlmJudge, needs ANTHROPIC_API_KEY
agent-eval run ... --judge none            # rubric only (same as --no-llm-judge)
agent-eval run ... --judge claude-agent-sdk  # the claude-agent-sdk package if installed, else claude-code
agent-eval run ... --judge-cmd 'my-llm --json --system {system}'   # anything else
AGENT_EVAL_JUDGE=codex agent-eval run ...  # the default for this shell
```

The default (`--judge auto`) is unchanged: `$AGENT_EVAL_JUDGE` if set, else
`api` when `ANTHROPIC_API_KEY` is present, else rubric only. CI needs none of
this. A preset whose binary is missing from `PATH` is a usage error (exit 2)
before any fixture runs; a judge that fails at run time (timeout, non-zero exit,
not logged in, output without a yes/no object) is a failed check `llm_request` /
`llm_answer` on that attempt, with the reason in the report, never a crash and
never a pass.

| `--judge` | runs | model | reads a credential? |
|---|---|---|---|
| `claude-code` | `claude -p --output-format json --model haiku --max-turns 1 --tools "" --restricted --strict-mcp-config --no-session-persistence --system-prompt <judge system prompt>`; the evidence and question on stdin | `haiku` alias (claude-haiku-5-5 on 2026-12-06) | no: Claude Code authenticates itself |
| `codex` | `codex exec --json --ephemeral --ignore-user-config --skip-git-repo-check -s read-only -c approval_policy="never" -`; system prompt + evidence + question on stdin | the account default (gpt-6.2-sol on 2026-12-06) | no: Codex authenticates itself |
| `claude-agent-sdk` | `claude_agent_sdk.query()` with the same system prompt, no tools, one turn (`pip install -e ".[agent-sdk]"`; without the package this choice falls back to the `claude-code` command) | `haiku` | no: the SDK drives the same `claude` executable |
| `api` | `POST https://api.anthropic.com/v1/messages` | `claude-sonnet-5-5` | `ANTHROPIC_API_KEY` from the environment |
| `--judge-cmd` | your command; `{system}` and `{prompt}` are replaced in the arguments, and what is not placed goes on stdin | yours | whatever your command does |

The exact preset arguments are `agent_eval.judge.JUDGE_COMMANDS`. Both presets
disable tools (`--tools ""`; a read-only sandbox for Codex, which has no flag to
remove its shell), isolate the judge from the user's settings, hooks and MCP
servers (`--restricted --strict-mcp-config`; `--ignore-user-config`), keep no
session on disk (`--no-session-persistence`; `--ephemeral`) and allow one model
turn. The judge system prompt, the `<evidence>` block, the closed question and
the expected `{"answer": "yes"|"no", "evidence": "<quote>"}` reply are the same
for every model judge (`JUDGE_SYSTEM` in `agent_eval/judge.py`); the quote lands
in the report so a human can check the grader.

## How the CLI's output is read

`CommandJudge.call_model` runs the command once with a timeout (300 s by
default) and hands stdout to `model_text_from_output`, which recognises three
shapes in order:

1. a single JSON object with a `result` key, the envelope `claude -p
   --output-format json` prints (the model's text is `result`; `is_error: true`
   is a failed `llm_request`);
2. JSON lines where every line has a `type`, the event stream `codex exec --json`
   prints (the text of the last `item.completed` whose item is an
   `agent_message`; an `error` or `turn.failed` event is a failed `llm_request`);
3. anything else is taken as the model's text.

Then the usual `_parse_answer` extracts the yes/no object. Both shapes were
verified against Claude Code 2.1.308 and Codex CLI 0.167.2 by running them on a
trivial prompt (`tests/test_command_judge.py` replays those outputs through
fake commands; the opt-in test `test_real_claude_code_judge_answers_the_closed_question_once`
calls the real `claude -p` once when it is installed).

## How this relates to your subscription

This is the same arrangement as Hermes Agent's experimental
`claude-subscription-directsdk` plugin and its `openai-codex` provider, stated
plainly:

- The judge runs **the unmodified, official CLI on your own machine, under your
  own account**. `agent-eval` never reads, copies or stores a token: it does not
  open `~/.claude`, the keychain, `~/.codex/auth.json` or any other credential
  file. If the CLI is not logged in, the judge fails the attempt with the CLI's
  own message.
- **Usage counts against your subscription's allowance** for headless / Agent
  SDK use (Claude Pro/Max; ChatGPT Plus/Pro for Codex), under each vendor's
  terms for that use. The `total_cost_usd` Claude Code prints is a list-price
  estimate, not a charge. Each fixture with a `judge.question` costs one short
  model call (the redacted transcript, at most 12,000 characters, plus the
  question); the shipped suite has three such fixtures.
- **The plain API path still exists** (`--judge api`) and is unchanged, as is
  running with no model judge at all.
- The judge's **conflict of interest** when the agent under test is the same
  CLI (Claude Code grading Claude Code) is real; `--judge codex` on Claude
  Code's runs, and vice versa, is the cheap cross-check.
  [docs/findings/cli-agents-2026-12.md](findings/cli-agents-2026-12.md) records
  one such run.

## Writing your own `--judge-cmd`

Any program that reads a prompt and prints a reply works:

```bash
agent-eval run --agent ... --judge-cmd "ollama run llama3.2"            # prompt on stdin, plain text out
agent-eval run --agent ... --judge-cmd "llm -s {system} {prompt}"       # placeholders in the arguments
```

Rules: the string is split with `shlex`; `{system}` and `{prompt}` are replaced
inside arguments; if `{prompt}` is absent the prompt goes on stdin, preceded by
the system prompt unless `{system}` was placed. The reply must contain a JSON
object with `"answer": "yes"` or `"no"`; prose around it is tolerated. From
Python: `CommandJudge(["ollama", "run", "llama3.2"], label="ollama", timeout=120)`.
