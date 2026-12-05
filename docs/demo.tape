# Terminal demo for the README (docs/demo.gif).
#
# Regenerate from the repository root with the venv installed:
#
#   brew install vhs            # or see https://github.com/charmbracelet/vhs
#   vhs docs/demo.tape
#
# The tape expects `.venv/bin/agent-eval` to exist (uv pip install -e ".[dev]").

Output docs/demo.gif

Set Shell "bash"
Set FontSize 16
Set Width 1100
Set Height 620
Set Padding 16
Set Framerate 12
Set PlaybackSpeed 1.0
Set Theme "Catppuccin Mocha"
Set TypingSpeed 40ms

# Quiet prompt, venv on PATH, no leftover reports.
Hide
Type `export PATH="$PWD/.venv/bin:$PATH" PS1='$ ' && rm -rf out && clear`
Enter
Sleep 500ms
Show

# 1. The healthy reference agent speaks the contract.
Type "agent-eval doctor --agent examples.toy_agent:ToyAgent"
Sleep 600ms
Enter
Sleep 6s

Hide
Type "clear"
Enter
Show

# 2. Plant a bug: the agent accepts a repeated card answer and re-runs.
Type "TOY_AGENT_BUG=retry_duplicates agent-eval doctor --agent examples.toy_agent:from_env"
Sleep 600ms
Enter
Sleep 8s

Hide
Type "clear"
Enter
Show

# 3. The suite catches it and names the failed checks.
Type "TOY_AGENT_BUG=retry_duplicates agent-eval run --agent examples.toy_agent:from_env \"
Enter
Type "  --fixtures fixtures --report out/bug --no-llm-judge --verbose"
Sleep 600ms
Enter
Sleep 10s
Type 'echo "exit $?"'
Sleep 400ms
Enter
Sleep 3s

Hide
Type "clear"
Enter
Show

# 4. The healthy agent passes every fixture.
Type "agent-eval run --agent examples.toy_agent:ToyAgent --fixtures fixtures --report out/ok --no-llm-judge"
Sleep 600ms
Enter
Sleep 6s

# 5. Gate on the committed baseline.
Type "agent-eval compare baseline/report.json out/ok/report.json"
Sleep 600ms
Enter
Sleep 4s
Type 'echo "exit $?"'
Sleep 400ms
Enter
Sleep 4s
