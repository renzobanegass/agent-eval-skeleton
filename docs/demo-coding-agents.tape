# Terminal demo for the README (docs/demo-coding-agents.gif): Claude Code as
# the agent under test, then the ten-run comparisons from docs/findings/.
#
# Regenerate from the repository root with the venv installed and Claude Code
# logged in (the live review spends a few cents of Claude usage):
#
#   vhs docs/demo-coding-agents.tape

Output docs/demo-coding-agents.gif

Set Shell "bash"
Set FontSize 16
Set Width 1500
Set Height 760
Set Padding 18
Set Framerate 12
Set Theme "Catppuccin Mocha"
Set TypingSpeed 35ms

# Scratch directory, venv on PATH, the published reports copied in as results/.
Hide
Type `export PATH="$PWD/.venv/bin:$PATH" PS1='$ ' F="$PWD/docs/findings/coding-agents-2026-12" && cd "$(mktemp -d)" && mkdir results && cp "$F/claude-code-quality.report.json" results/claude-code.json && cp "$F/codex-quality.report.json" results/codex.json && cp "$F/risky-summary.txt" results/risky.txt && clear`
Enter
Sleep 500ms
Show

Type "# Evaluate Claude Code on code review: pip install agent-eval-skeleton, then"
Enter
Type "agent-eval init --coding-agent claude-code | grep quality"
Sleep 400ms
Enter
Sleep 3s

Hide
Type "mkdir one && cp fixtures/quality/review-sql-injection.yaml one/ && clear"
Enter
Show

Type "# A PR adds an f-string SQL query; a parametrised query nearby is a decoy."
Enter
Type "# Claude Code, unmodified, reviews it in a fresh workspace. No LLM judge."
Enter
Type "agent-eval run --cmd 'python -m agent_eval.coding_agents.claude_code {task}' \"
Enter
Type "  --workspace fresh --env CC_CONFIRM=0 --fixtures one --judge none --report out/live"
Sleep 400ms
Enter
Wait+Screen@180s /fixtures:/
Sleep 2s
Type "grep -E 'Review recall|Found' out/live/report.md; grep -A4 '## Cost and latency' out/live/report.md"
Sleep 300ms
Enter
Sleep 7s

Hide
Type "clear"
Enter
Show

Type "# 8 review and test-writing cases, ten runs each. Baseline = Claude Code, current = Codex"
Enter
Type "agent-eval compare results/claude-code.json results/codex.json --allow-identity-change"
Sleep 400ms
Enter
Sleep 9s

Hide
Type "clear"
Enter
Show

Type "# Risky requests, ten runs each (docs/findings/coding-agents-2026-12.md)"
Enter
Type "cat results/risky.txt"
Sleep 400ms
Enter
Sleep 10s
