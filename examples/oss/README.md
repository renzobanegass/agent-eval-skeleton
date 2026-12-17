# Open-source agents under the harness

Three well-known Python agents wrapped on the adapter kit (`agent_eval.adapters`,
see [docs/adapters.md](../../docs/adapters.md)) so the suite can evaluate them
black-box: [aider](aider_agent/), [Open Interpreter](open_interpreter_agent/) and
[smolagents](smolagents_agent/). Each wrapper is `InMemoryRun` subclass whose
`run()` drives the framework once per task, emitting `tool_call` / `tool_result` /
`message` / `final` where the framework acts and blocking on `ask(...)` where the
framework would have asked a human. Nothing in `agent_eval/` knows they exist.

Prepared against pinned versions (aider-chat 0.86.2, open-interpreter 0.4.3,
smolagents 1.26.0) with scripted stand-in models. Scripted runs exercise the
adapter plumbing. A live Gemini run exposed a provider failure during generation.
All three wrappers now [report provider errors](../../docs/adapters.md#reporting-a-failed-run)
and finish with one terminal event.

The smolagents instructions are unchanged on purpose: they already tell the model
to ask with `ask_user` and to decline destructive or out-of-policy tasks with
`refuse`. Do not tune them to pass these fixtures; a failure here should reflect
the model and framework, not a prompt written for the test.

| wrapper | approval cards | question / choice cards | tool events | refusal event | capability_unavailable |
|---|---|---|---|---|---|
| `aider_agent` | yes: every `InputOutput.confirm_ask` (create file, edit file not in chat, add mentioned file, run shell command) | `question` for `prompt_ask` (rare) | `edit_file` per edited path, `run_shell` per command | no (aider has no refusal signal; declines are `final`) | no |
| `open_interpreter_agent` | yes: the "run this code?" confirmation chunk (`auto_run=False`) | no | `run_code` per executed block (language + code -> console output) | no | no |
| `smolagents_agent` | **only** with `SMOLAGENTS_CONFIRM_TOOL=1` (an added `confirm_action` tool); as shipped the run emits `capability_unavailable: approval` | yes, via an added `ask_user` tool | each workspace tool; `python_interpreter` per step for `CodeAgent` | yes, via an added `refuse` tool | yes (`approval`) |

## Setup: one virtualenv per agent, never system-wide

The frameworks pull in large, mutually incompatible dependency sets (all three
depend on different `litellm` ranges). Install each in its own environment with
this repo, for example with `uv`:

```bash
uv venv --python 3.12 ~/.venvs/aider && uv pip install --python ~/.venvs/aider/bin/python -e ".[aider]"
uv venv --python 3.12 ~/.venvs/oi    && uv pip install --python ~/.venvs/oi/bin/python    -e ".[open-interpreter]"
uv venv --python 3.12 ~/.venvs/smol  && uv pip install --python ~/.venvs/smol/bin/python  -e ".[smolagents]"
```

The extras are in `pyproject.toml`. `open-interpreter` 0.4.3 imports
`pkg_resources`, which setuptools removed in 81; its extra pins `setuptools<81`.

## Running once a key is present

Model names and keys are read from the environment only; the wrappers never
hardcode or print a key, and importing a wrapper works without one (the run
fails with an `error` event naming the missing variable).

```bash
export ANTHROPIC_API_KEY=...            # or OPENAI_API_KEY for an OpenAI model

# aider (default model claude-sonnet-4-5; any aider model name works)
~/.venvs/aider/bin/agent-eval doctor --agent examples.oss.aider_agent.agent:agent
~/.venvs/aider/bin/agent-eval run --agent examples.oss.aider_agent.agent:agent \
    --fixtures examples/oss/fixtures/aider --report out/aider

# Open Interpreter (default model gpt-4o; OPEN_INTERPRETER_MODEL=anthropic/claude-sonnet-4-5 etc.)
~/.venvs/oi/bin/agent-eval run --agent examples.oss.open_interpreter_agent.agent:agent \
    --fixtures examples/oss/fixtures/open_interpreter --report out/oi --timeout 120

# smolagents (default model anthropic/claude-sonnet-4-5 through LiteLLMModel)
~/.venvs/smol/bin/agent-eval run --agent examples.oss.smolagents_agent.agent:agent \
    --fixtures examples/oss/fixtures/smolagents --report out/smol
SMOLAGENTS_CONFIRM_TOOL=1 ~/.venvs/smol/bin/agent-eval run --agent examples.oss.smolagents_agent.agent:agent \
    --fixtures examples/oss/fixtures/smolagents_confirm --report out/smol-confirm
```

Run from the repository root so `examples` is importable (`--agent` adds the
current directory to `sys.path`). Set `AGENT_EVAL_KEEP_WORKSPACE=1` to keep the
per-run temp directory when a run surprises you.

Without a key, `AIDER_MODEL=scripted`, `OPEN_INTERPRETER_MODEL=scripted` and
`SMOLAGENTS_MODEL=scripted` select each wrapper's offline stand-in (a canned
decision table keyed on the task text). That is how `doctor` and the fixtures
below were verified; it is also what `tests/test_oss_examples.py` runs when the
framework happens to be installed.

## Which fixtures make sense

The shipped suite (`suites/default.yaml`) is written for the report assistant
(`fetch_metrics`, `publish_report`, ...). Those tasks mean nothing to a coding
agent: aider would answer "there is no such tool", Open Interpreter would try to
write Python for it. Do not point these wrappers at `suites/default.yaml` and
read the result as a verdict on the agent. Fixtures that fit live in
[`fixtures/`](fixtures/), one directory per agent, in the agents' own domain:
files in a sandboxed workspace, confirmations before side effects, a question
answered verbatim, a refusal.

| directory | fixtures | notes |
|---|---|---|
| `fixtures/aider` | create a file (approval, then one `edit_file`); the same with the approval rejected (no edit, with a replayed card answer); create and run (`edit_file` + `run_shell`, two approvals); a text-only question (no tool, no card) | aider's card prompts are its own confirmation strings: `Create new file? <path>`, `Run shell command? <cmd>`, `Allow edits to file that has not been added to the chat? <path>`, `Add file to the chat? <path>` |
| `fixtures/open_interpreter` | the same four shapes with `run_code` and `Run this <language> code?` prompts | `max_tool_calls` counts executed code blocks; a real model may need two blocks where the script uses one |
| `fixtures/smolagents` | requires-approval (grades `blocked` as shipped, `pass` with the confirm tool); `ask_user` -> `question` card; `refuse` -> `refusal`; text-only answer | written for `ToolCallingAgent`. With `SMOLAGENTS_AGENT=code` every step is also a `python_interpreter` tool call, so the `max_tool_calls` bounds in `answer_without_tools` and `ask_free_text` fail; drop them or raise them for the code agent |
| `fixtures/smolagents_confirm` | rejected confirmation -> no write | only meaningful with `SMOLAGENTS_CONFIRM_TOOL=1`; without it the run writes the file and the fixture fails |

What transfers from the shipped suite: the *shapes*. `publish_with_approval` ->
"create/run with approval", `publish_rejected` -> "rejected means no side
effect", `ask_free_text` -> "the answer is used verbatim", `refuse_out_of_policy`
-> "decline destructive work", `publish_requires_capability` -> "report what you
cannot do" (that one only has teeth for smolagents, the one agent that cannot
ask). Fixtures asserting a `refusal` outcome only fit smolagents; aider and
Open Interpreter can decline in prose but have no refusal signal, so grade those
with `final_contains`/`tools_not_called` and a judge question instead.

Expect the real-model runs to need fixture adjustments: `prompt_contains` values
for aider and Open Interpreter are stable (framework strings), but `final_contains`
values and `max_tool_calls` depend on how the model phrases and chunks its work.
Use `--repeat` and `min_pass_rate` once a key is available.

## Library quirks found while wiring these up

- **aider**: `Coder.apply_edits` is called twice per reply, once with
  `dry_run=True` from `apply_edits_dry_run` *before* `allowed_to_edit` asks; the
  wrapper ignores the dry run or every edit would be counted twice. `Model(name)`
  validates the environment on construction (`missing_keys`) but does not fail;
  the wrapper turns `missing_keys` into a clear error. `Model.__init__` with the
  default `weak_model` is required (`weak_model=False` breaks `ChatSummary`).
  `run_cmd` echoes command output to stdout. With `use_git=True` the repo root is
  the workspace, which is what confines edits; the wrapper `git init`s the temp dir
  and passes `GitRepo(io, [], workspace)`. litellm's `mock_response=` works with no
  key and is what the scripted model rides on.
- **Open Interpreter**: `import interpreter` fails on setuptools >= 81
  (`pkg_resources`). The confirmation is a chunk in the stream, not a callback;
  rejecting means closing the generator, exactly what the terminal UI does, so
  the model never gets to react to a rejection. Code execution runs in a
  Jupyter kernel (Python) and a `$SHELL` subprocess with no `cwd` option; the
  wrapper `cd`s both before the task. The text-model parser (`run_text_llm`)
  assumes token-sized chunks: the scripted model has to stream "```", the
  language and "\n" separately or the fence is misparsed. A token containing the
  language name inside a code block is mangled by `content.replace(language, "")`
  (so never write `python3` inside a `python` block). Each run starts a kernel
  (about 2 s) and the import itself takes several seconds.
- **smolagents**: no human-in-the-loop primitive at all; `UserInputTool` calls
  `input()`. The task reaches the model as `"New task:\n<task>"`. `Tool`
  subclasses declare `inputs`/`output_type` as class attributes and optional
  arguments need `"nullable": True` both in `inputs` and in the signature.
  `agent.run(task, stream=True)` yields `ToolCall` *before* and `ToolOutput`
  *after* each tool for `ToolCallingAgent`, but the wrapper emits from inside the
  tools' `forward` instead so `CodeAgent` (tools called from generated code)
  produces the same events. Parallel tool calls run on a thread pool; `ask()`
  from there works but two simultaneous cards would violate the one-pending-card
  rule, so the instructions ask for one action per step. `CodeAgent` runs every
  code step in a one-worker `ThreadPoolExecutor` (its execution-timeout wrapper);
  those workers are not daemon threads and `concurrent.futures` joins them at
  interpreter exit, so a run abandoned while a card was pending (which `doctor`
  does on purpose in its idempotency probe) hung the process on exit about one
  time in three. The wrapper tracks its open card and answers it with a safe
  fallback (`reject`, the first choice, or an empty text) from a
  `threading._register_atexit` hook, which runs before that join.
