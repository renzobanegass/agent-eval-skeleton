# aider under the harness

[aider](https://aider.chat) (`aider-chat`, developed against 0.86.2) wrapped as an
in-process `Agent`: `agent-eval run --agent examples.oss.aider_agent.agent:agent`.
Install in its own virtualenv with `pip install -e ".[aider]"`.

## Programmatic API used

- `aider.coders.Coder.create(main_model=Model(name), io=InputOutput(...), repo=GitRepo(io, [], root), ...)`
  builds the coder; `coder.run(with_message=task)` runs one turn (plus aider's own
  reflections on malformed edits) and returns the assistant text.
- Confirmations all go through `InputOutput.confirm_ask(question, subject=...)`
  (`aider/io.py`). Call sites in `aider/coders/base_coder.py`: `allowed_to_edit`
  ("Create new file?", "Allow edits to file that has not been added to the chat?"),
  `check_for_file_mentions` ("Add file to the chat?"), `handle_shell_commands`
  ("Run shell command?" / "Run shell commands?", `explicit_yes_required=True`),
  plus bookkeeping prompts ("Add command output to the chat?", "Attempt to fix
  lint errors?", "Add URL to the chat?").
- Edits are applied in `Coder.apply_edits(edits)`; shell commands run through
  `aider.run_cmd.run_cmd(command, cwd=root)` imported into `base_coder`.

## What maps to what

| aider | harness |
|---|---|
| `confirm_ask(question, subject)` for a decision | `card` kind `approval`, prompt `"<question> <subject>"` (e.g. `Create new file? hello.py`, `Run shell command? python3 hello.py`), options `approve`/`reject`; `approve` returns True to aider |
| `confirm_ask` for bookkeeping (`DEFAULT_AUTO_ANSWERS`, override with `AIDER_AUTO_CONFIRM="question=yes;question=no"`) | answered silently (command output is added to the chat; lint/test fix loops and URLs are declined) |
| `prompt_ask(question)` | `card` kind `question` |
| `apply_edits(edits)` (not the `dry_run=True` pass) | one `tool_call` `edit_file {path, edits}` + `tool_result` per edited path; the approval card for a new/unknown path comes first, from `allowed_to_edit` |
| `run_cmd(command)` | `tool_call` `run_shell {command}` + `tool_result {exit_status, output}` (`status: error` on non-zero exit); always `cwd` = the run's workspace |
| `tool_error(...)` and "Skipping edits to ..." | `message` |
| the returned assistant text minus SEARCH/REPLACE and shell fences | `final` (aider has no refusal signal) |
| exception out of `Coder.run` | `error` |

`GET /runs/{id}.state`: `files_edited` (sorted paths), `edits_applied`,
`shell_commands`, `shell_failures`. Identity: `{"name": "aider", "version", "model"}`.

## Configuration (environment only)

| variable | meaning |
|---|---|
| `AIDER_MODEL` | model name aider accepts (default `claude-sonnet-4-5`); `scripted` selects the offline stand-in |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | read by litellm; the wrapper only checks presence (`require_api_key`) and surfaces aider's own `missing_keys` as an `error` event |
| `AIDER_AUTO_CONFIRM` | `;`-separated `question=yes|no` overrides for prompts that should not be cards |
| `AGENT_EVAL_KEEP_WORKSPACE` | keep the temp repo of each run |

## Sandbox

Each run creates a temp directory, `git init`s it (aider works best with a repo
and the repo root is what confines `allowed_to_edit` and `run_cmd`), seeds it from
`context.files` (relative path -> text) and removes it before the terminal event.
`auto_commits`, `dirty_commits`, `auto_lint`, `auto_test`, repo map and URL
detection are off so the only side effects are the edits and commands the model
proposes. Shell commands still run on the host with the venv's PATH; the
sandbox is a working directory, not a container.

## Scripted model

`AIDER_MODEL=scripted` installs `ScriptedModel`, a `Model` subclass whose
`send_completion` returns `litellm.completion(..., mock_response=text)`, so aider's
real parsing (`show_send_output`, edit-block parsing, shell-fence detection) runs
on canned text. The decision table (`default_script`): `doctor:` creates
`doctor.txt`; a task mentioning `hello.py` creates it (and proposes `python3
hello.py` when the task says "run"); "2+2" is answered as text. Verified with
`agent-eval doctor` (all probes ok) and `examples/oss/fixtures/aider` (4/4 pass).

## Limits

- Untested against a real model (no key available while this was written).
- `ConfirmGroup` "all"/"skip all" preferences are ignored: every confirmation is
  its own card.
- A rejected card produces whatever text aider had already generated plus a
  `message` "Skipping edits to <path>"; aider does not call the model again.
- aider prints shell output to stdout as commands run.
