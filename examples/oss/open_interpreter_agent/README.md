# Open Interpreter under the harness

[Open Interpreter](https://github.com/OpenInterpreter/open-interpreter)
(`open-interpreter`, developed against 0.4.3) wrapped as an in-process `Agent`:
`agent-eval run --agent examples.oss.open_interpreter_agent.agent:agent`. Install in
its own virtualenv with `pip install -e ".[open-interpreter]"` (the extra pins
`setuptools<81` because 0.4.3 imports `pkg_resources`).

## Programmatic API used

- `OpenInterpreter(auto_run=False, ...)`; `interpreter.chat(task, display=False,
  stream=True)` returns a generator of LMC chunks (`role`, `type`, `format`,
  `content`, with `start`/`end` flag chunks around each message).
- The "run this code?" hook: with `auto_run=False`, `core/respond.py` yields
  `{"role": "computer", "type": "confirmation", "format": "execution", "content":
  {"type": "code", "format": <language>, "content": <code>}}` right before running
  a block. The terminal UI (`terminal_interface.py`) `input()`s there; on "n" it
  appends `"I have declined to run this code."` as a user message and breaks out
  of the loop. `core/core.py` only forwards that chunk when `auto_run` is False.
- Code runs in `interpreter.computer.run(language, code, stream=True)`: Python in a
  Jupyter kernel, shell in a `$SHELL` subprocess; output arrives as
  `{"role": "computer", "type": "console", "format": "output"}` chunks.
- The model is `interpreter.llm` (litellm underneath; `llm.model`, `llm.api_key`);
  `interpreter.llm.completions` is a replaceable callable, which is where the
  scripted stand-in plugs in.

## What maps to what

| Open Interpreter | harness |
|---|---|
| `confirmation` chunk | `card` kind `approval`, prompt `Run this <language> code?\n\n<code>`, options `approve`/`reject` |
| approve | the generator continues, the code runs: `tool_call` `run_code {language, code}` |
| reject | `interpreter.messages` gets `"I have declined to run this code."`, the generator is closed, `final` "Stopped: the user declined to run the proposed <language> code." (no tool events) |
| console `output` chunks up to the console `end` flag | `tool_result {language, output}`; `status: error` when the output contains a Python traceback, else `ok` (there are no exit codes) |
| assistant `message` before a code block | `message` |
| assistant `message` after the last block | `final` (no refusal signal) |
| `OPEN_INTERPRETER_AUTO_RUN=1` | no confirmation chunk: `tool_call` is emitted when the console output starts |
| more than `OPEN_INTERPRETER_MAX_BLOCKS` executions | `error` (loop guard) |

`GET /runs/{id}.state`: `code_blocks_run`, `declined`, `languages`. Identity:
`{"name": "open-interpreter", "version", "model"}`.

## Configuration (environment only)

| variable | meaning |
|---|---|
| `OPEN_INTERPRETER_MODEL` | litellm model name (default `gpt-4o`, Open Interpreter's own default); `scripted` for the offline stand-in |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | read by litellm; presence checked, never printed |
| `OPEN_INTERPRETER_AUTO_RUN` | `1` skips confirmations (tool events only, no cards) |
| `OPEN_INTERPRETER_MAX_BLOCKS` | loop guard, default 8 |
| `AGENT_EVAL_KEEP_WORKSPACE` | keep the temp workspace |

## Sandbox

Every run constructs its own `OpenInterpreter` (so its own kernel and shell),
disables telemetry, conversation history, the `computer` API import and skills,
restricts languages to Python and shell, `cd`s both executors into a fresh temp
directory (seeded from `context.files`), adds the directory to
`custom_instructions`, and terminates the executors and removes the directory
before the terminal event. The code still runs on the host; the sandbox is a
working directory, not a container.

## Scripted model

`OPEN_INTERPRETER_MODEL=scripted` sets `llm.completions` to `ScriptedCompletions`,
which streams canned text as litellm-shaped `{"choices": [{"delta": {"content":
token}}]}` chunks, token by token because `run_text_llm` detects fences from
small chunks. `default_script`: `doctor:` writes `doctor.txt` in Python then says
done; `hello.py` tasks write the file and, when asked to "run", run `python3
hello.py` in the shell; "2+2" is text only. Verified with `agent-eval doctor`
(all probes ok) and `examples/oss/fixtures/open_interpreter` (4/4 pass).

## Limits

- Untested against a real model.
- A rejection ends the run; the model never sees "I have declined" (same as the
  terminal UI, where control returns to the user).
- `tool_result.status` is a heuristic on the output text.
- Startup is slow (several seconds to import, about two to start the kernel), so
  raise `--timeout` for suites.
