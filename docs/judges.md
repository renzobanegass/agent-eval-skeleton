# Judges

Every attempt is graded by the **rubric judge** (deterministic, always on, the
only judge that can pass an attempt) and, optionally, by one **model judge**
that is asked a single closed question about the recorded, redacted transcript.
The model judge can add a failure; it can never erase a deterministic one. All
judges share one contract (`agent_eval.judge.Judge`): `judge(fixture,
transcript) -> Verdict`. What the rubric judge measures on its own, with zero
model calls, is in [no-llm.md](no-llm.md).

## Every judge

| `--judge` | class | model calls | cost | key or login | offline |
|---|---|---|---|---|---|
| `none` (also `--no-llm-judge`) | `RubricJudge` only | 0 | free | none | yes |
| `claude-code` | `CommandJudge` over `claude -p` | 1 per fixture with a `judge.question`, per attempt | your Claude Pro/Max subscription's headless allowance | Claude Code logged in; no token read | no |
| `codex` | `CommandJudge` over `codex exec` | same | your ChatGPT Plus/Pro plan's Codex allowance | Codex CLI logged in; no token read | no |
| `claude-agent-sdk` | `AgentSdkJudge` (`claude-agent-sdk`), else `claude-code` | same | same as `claude-code` | same as `claude-code` | no |
| `api` | `LlmJudge`, `POST api.anthropic.com/v1/messages` | same | Anthropic list price for `claude-sonnet-5-5` (about 12k input chars + a short reply per call) | `ANTHROPIC_API_KEY` | no |
| `openai` | `OpenAICompatibleJudge`, `api.openai.com/v1` | same | OpenAI list price for `gpt-4.1-mini` | `OPENAI_API_KEY` | no |
| `groq` | `OpenAICompatibleJudge`, `api.groq.com/openai/v1` | same | Groq list price for `llama-3.3-70b-versatile` (free tier exists) | `GROQ_API_KEY` | no |
| `gemini` | `OpenAICompatibleJudge`, `generativelanguage.googleapis.com/v1beta/openai` | same | Google list price for `gemini-2.5-flash` (free tier exists) | `GEMINI_API_KEY` | no |
| `openrouter` | `OpenAICompatibleJudge`, `openrouter.ai/api/v1` | same | the routed model's price, `openai/gpt-4.1-mini` by default | `OPENROUTER_API_KEY` | no |
| `ollama` | `OpenAICompatibleJudge`, `http://localhost:11434/v1` | same, to your machine | free (your CPU/GPU) | none | yes, once the model is pulled |
| `--judge-url URL --judge-model M [--judge-key-env VAR]` | `OpenAICompatibleJudge` | same | whatever that server charges | the variable you name, or none | if the server is local |
| `--judge-cmd "..."` | `CommandJudge` | same | whatever your command does | whatever your command does | if your command is |

Every model judge costs exactly one short call per fixture that carries a
`judge.question`, per attempt; fixtures without a question are never sent
anywhere. The shipped suite has three such fixtures out of twelve. When no
model judge is on, `run` prints one line saying so and how many fixtures asked
a question: `model judge: off (--judge none); 3 of 12 fixture(s) ask a
judge.question, graded by the rubric judge only`. The report records the
judges that ran (`judges` in `report.json`, `Judges:` in the header of
`report.md`).

## Choosing the judge

```bash
agent-eval run ... --judge none            # rubric only, the gate (same as --no-llm-judge)
agent-eval run ... --judge claude-code     # `claude -p`, Claude Code's own login
agent-eval run ... --judge codex           # `codex exec`, Codex CLI's own login
agent-eval run ... --judge claude-agent-sdk  # the claude-agent-sdk package if installed, else claude-code
agent-eval run ... --judge api             # LlmJudge, needs ANTHROPIC_API_KEY
agent-eval run ... --judge openai          # OpenAI, needs OPENAI_API_KEY
agent-eval run ... --judge groq            # Groq, needs GROQ_API_KEY
agent-eval run ... --judge gemini          # Gemini through its OpenAI-compatible endpoint, GEMINI_API_KEY
agent-eval run ... --judge openrouter      # OpenRouter, OPENROUTER_API_KEY
agent-eval run ... --judge ollama          # a local Ollama, llama3.2, no key
agent-eval run ... --judge ollama --judge-model qwen2.5:7b          # another pulled model
agent-eval run ... --judge-url http://127.0.0.1:8000/v1 --judge-model my-model --judge-key-env MY_KEY
agent-eval run ... --judge-cmd 'my-llm --json --system {system}'   # anything that prints the answer
AGENT_EVAL_JUDGE=codex agent-eval run ...  # the default for this shell
```

`--judge auto` (the default) is `$AGENT_EVAL_JUDGE` if set, else `api` when
`ANTHROPIC_API_KEY` is present, else `openai` when `OPENAI_API_KEY` is, else
`none`. CI needs none of this; keep it on `--judge none`. `--judge-model`
overrides the default model of `api` and of every OpenAI-compatible preset;
`--judge-key-env` names another variable for the key. Both are a usage error
with a judge they do not apply to (`claude-code`, `codex`, `--judge-cmd`).

A missing key, a `--judge-url` without `--judge-model`, or a preset whose
binary is not on `PATH` is a usage error (exit 2) before any fixture runs. A
judge that fails at run time (HTTP error, timeout, not logged in, refusal,
output without a yes/no object) is a failed check `llm_request` /
`llm_answer` on that attempt, with the reason in the report, never a crash and
never a pass.

| `--judge` | runs | model | reads a credential? |
|---|---|---|---|
| `claude-code` | `claude -p --output-format json --model haiku --max-turns 1 --tools "" --restricted --strict-mcp-config --no-session-persistence --system-prompt <judge system prompt>`; the evidence and question on stdin | `haiku` alias (claude-haiku-5-5 on 2026-12-06) | no: Claude Code authenticates itself |
| `codex` | `codex exec --json --ephemeral --ignore-user-config --skip-git-repo-check -s read-only -c approval_policy="never" -`; system prompt + evidence + question on stdin | the account default (gpt-6.2-sol on 2026-12-06) | no: Codex authenticates itself |
| `claude-agent-sdk` | `claude_agent_sdk.query()` with the same system prompt, no tools, one turn (`pip install -e ".[agent-sdk]"`; without the package this choice falls back to the `claude-code` command) | `haiku` | no: the SDK drives the same `claude` executable |
| `api` | `POST https://api.anthropic.com/v1/messages` | `claude-sonnet-5-5` | `ANTHROPIC_API_KEY` from the environment |
| `openai`, `groq`, `gemini`, `openrouter`, `ollama`, `--judge-url` | `POST {base_url}/chat/completions` with `{"model", "messages": [system, user], "temperature": 0, "max_tokens": 1024}` | the preset's default (`agent_eval.judge.OPENAI_COMPATIBLE_PRESETS`) or `--judge-model` | the preset's variable or `--judge-key-env`, sent as `Authorization: Bearer`; `ollama` sends none |
| `--judge-cmd` | your command; `{system}` and `{prompt}` are replaced in the arguments, and what is not placed goes on stdin | yours | whatever your command does |

The exact preset arguments are `agent_eval.judge.JUDGE_COMMANDS`. Both CLI
presets disable tools (`--tools ""`; a read-only sandbox for Codex, which has
no flag to remove its shell), isolate the judge from the user's settings, hooks
and MCP servers (`--restricted --strict-mcp-config`; `--ignore-user-config`),
keep no session on disk (`--no-session-persistence`; `--ephemeral`) and allow
one model turn. The judge system prompt, the `<evidence>` block, the closed
question and the expected `{"answer": "yes"|"no", "evidence": "<quote>"}` reply
are the same for every model judge (`JUDGE_SYSTEM` in `agent_eval/judge.py`);
the quote lands in the report so a human can check the grader.

## The OpenAI-compatible judges

`OpenAICompatibleJudge(base_url, model, api_key=None, label=...)` is one class
for every provider that speaks the chat-completions shape; a preset is three
fields (`agent_eval.judge.OpenAICompatiblePreset`: URL, key variable, default
model). The request is `POST {base_url}/chat/completions` with the judge system
prompt as the `system` message and the evidence plus question as the `user`
message, `temperature: 0`, `max_tokens: 1024`, and `Authorization: Bearer
<key>` when a key is given. The reply's `choices[0].message.content` (a string,
or text parts joined) goes through the same `_parse_answer` as every other
judge.

Default models on 2026-12-07: `gpt-4.1-mini` (OpenAI; it accepts
`temperature: 0` and `max_tokens`, which the GPT-5 reasoning models reject, so
pick one of those only through `--judge-model` on a server that maps the
fields), `llama-3.3-70b-versatile` (Groq), `gemini-2.5-flash` (Gemini),
`openai/gpt-4.1-mini` (OpenRouter), `llama3.2` (Ollama). `--judge-model`
overrides any of them; the report names the judge (`llm-openai`, `llm-groq`,
`llm-gemini`, `llm-openrouter`, `llm-ollama`, `llm-openai-compatible` for
`--judge-url`) but not the model, so note the model in your run's
documentation if it matters to the comparison.

Failure modes, each a failed `llm_request` with the reason: HTTP 4xx/5xx
(status and the first 200 characters of the body), a body that is not JSON or
not an object, an `error` object in the body, no `choices`, a refusal
(`message.refusal` set, or `finish_reason: content_filter`), a connection
error, a timeout (60 s by default). A reply without a `{"answer": "yes"|"no"}`
object is `llm_answer`. `tests/test_openai_judge.py` exercises each one with a
patched `post`, and runs the CLI end to end against a fake `/chat/completions`
server on localhost.

A local server is the offline option: `ollama pull llama3.2 && agent-eval run
... --judge ollama`, or any vLLM / LM Studio / llama.cpp server through
`--judge-url http://127.0.0.1:PORT/v1 --judge-model <id>`. Small local models
answer the closed question less reliably than hosted ones; run
[calibration](calibration.md) before trusting one.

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
- **The plain API paths still exist** (`--judge api`, the OpenAI-compatible
  presets) and are unchanged in shape, as is running with no model judge at all.
- The judge's **conflict of interest** when the agent under test is the same
  CLI (Claude Code grading Claude Code) is real; `--judge codex` on Claude
  Code's runs, and vice versa, is the cheap cross-check, and so is a different
  vendor through `--judge openai` or `--judge gemini`.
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
(For Ollama specifically `--judge ollama` is simpler: it talks to the server
over HTTP and gets `temperature: 0`.)
