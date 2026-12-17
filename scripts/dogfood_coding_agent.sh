#!/usr/bin/env bash
# Manual only. Runs on the operator's Claude Code account.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d "${TMPDIR:-/tmp}/agent-eval-dogfood.XXXXXXXX")
echo "Workspace $work"
mkdir -p "$work/project/examples"
cp "$root/examples/__init__.py" "$work/project/examples/"
cp -R "$root/examples/toy_agent" "$work/project/examples/"
cp "$root/AGENTS.md" "$work/project/"
cd "$work/project"
if ! command -v claude >/dev/null; then
    echo "Claude Code unavailable. Skipping the trial." >&2
    exit 0
fi
unset PYTHONPATH AGENT_EVAL_HEADERS AGENT_EVAL_VERIFY_URL AGENT_EVAL_JUDGE TOY_AGENT_BUG TOY_MISSING_CAPABILITY
echo "Transcript $work/transcript.jsonl"
claude -p 'Evaluate the agent in this repo with agent-eval-skeleton; follow AGENTS.md' \
    --verbose --output-format stream-json >"$work/transcript.jsonl" 2>"$work/stderr.log"
