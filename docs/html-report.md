# HTML reports

Share one file with someone who wants to see what failed and what the agent did.
Try the [demo report](examples/report.html) or make one locally.

```bash
agent-eval demo --report out/demo
agent-eval html out/demo/buggy
agent-eval html out/demo/healthy --out out/healthy.html
```

Open `out/demo/buggy/report.html` in a browser. It works offline, in light or
dark mode, with JavaScript disabled.

The table lists each fixture, its status, failed checks and tool calls.
Repeated runs show the minimum, median and maximum call counts and any
requested pass^k columns. Open a fixture to see each attempt's findings,
then the task, cards, scripted answers, tool calls, results and messages in
order. Judge verdicts and quotes follow the transcript.

Use `--html` with `run`, `regrade` or `matrix` to write `report.html` in the
report directory. For a matrix, select a target in the first table to jump
to its results on the same page.

The renderer reads only saved reports and transcripts. It keeps their
redactions and uses the report's date if present. The harness normally
omits dates. Review the contents before sharing, just as you would for the
transcripts.
