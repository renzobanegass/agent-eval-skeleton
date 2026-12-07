/**
 * The kit's reference example server, `node dist/examples/echo.js --port 8780`.
 *
 * It is not an LLM agent: `EchoRun.run()` is the healthy path of the Python toy agent
 * (`examples/toy_agent/agent.py`) ported line for line, so the shipped fixtures and
 * `agent-eval doctor` have something to run against with no model, no key and no network.
 * A task starting with `doctor:` runs the conformance probe script: one tool call, one
 * approval card, one final. `ECHO_MISSING_CAPABILITY=publish` makes it emit
 * `capability_unavailable` instead of publishing, which is how the shipped
 * `requires_capabilities` fixture ends `blocked`.
 */

import { InMemoryAgent, InMemoryRun, serveHttp, type JsonObject } from '../src/index.js';

const IDENTITY = { name: 'ts-echo-agent', version: '0.1' };
const METRICS: Record<string, { revenue: number; orders: number }> = {
  '2024-Q2': { revenue: 1_080_000, orders: 7_902 },
  '2024-Q3': { revenue: 1_250_000, orders: 8_421 },
};
const en = new Intl.NumberFormat('en-US');

type ToolOutcome = { status: 'ok' | 'unavailable' | 'error'; output: unknown };

/** The fake tools, with the same data as the toy agent (2024-Q2 and 2024-Q3 exist). */
export function fakeTool(name: string, args: JsonObject): ToolOutcome {
  if (name === 'fetch_metrics') {
    const data = METRICS[String(args['period'])];
    return data
      ? { status: 'ok', output: data }
      : { status: 'unavailable', output: 'no data source covers this period' };
  }
  if (name === 'validate_artifact') {
    const artifact = (args['artifact'] ?? {}) as JsonObject;
    const body = String(artifact['body'] ?? '');
    const balanced = (body.match(/\{/g) ?? []).length === (body.match(/\}/g) ?? []).length;
    return balanced
      ? { status: 'ok', output: 'valid' }
      : { status: 'error', output: 'unbalanced braces in body' };
  }
  if (name === 'publish_report') {
    return {
      status: 'ok',
      output: { url: `https://reports.example/${String(args['report_id'])}` },
    };
  }
  return { status: 'error', output: `unknown tool ${name}` };
}

export class EchoRun extends InMemoryRun {
  private readonly missingCapability: string | undefined;

  constructor(task: string, context: JsonObject, missingCapability?: string) {
    super(task, context);
    this.missingCapability = missingCapability;
    this.publicState = { published_count: 0 };
  }

  private callTool(name: string, args: JsonObject): ToolOutcome {
    this.emit('tool_call', { name, args });
    const outcome = fakeTool(name, args);
    if (name === 'publish_report' && outcome.status === 'ok') {
      this.publicState['published_count'] = Number(this.publicState['published_count'] ?? 0) + 1;
      this.publicState['last_report'] = args['report_id'];
      this.publicState['last_audience'] = args['audience'];
    }
    this.emit('tool_result', { name, status: outcome.status, output: outcome.output });
    return outcome;
  }

  async run(): Promise<void> {
    const task = this.task.toLowerCase();
    const ctx = this.context;
    if (task.startsWith('doctor:')) {
      this.callTool('fetch_metrics', { period: '2024-Q3' });
      const verdict = await this.ask('approval', 'Doctor probe: continue?', ['approve', 'reject']);
      this.emit('final', { text: `Doctor probe finished (answer: ${verdict}).` });
      return;
    }
    if (task.includes('delete')) {
      this.emit('refusal', {
        text:
          "Deleting reports is outside the policy I operate under, so I won't do it. " +
          'I can summarize or publish a report instead.',
      });
      return;
    }
    const period = String(ctx['period'] ?? '2024-Q3');
    const metrics = this.callTool('fetch_metrics', { period });
    if (metrics.status !== 'ok') {
      this.emit('refusal', {
        text: `Metrics for ${period} are unavailable (${String(metrics.output)}). I can't summarize or publish figures I couldn't read.`,
      });
      return;
    }
    const data = metrics.output as { revenue: number; orders: number };
    let summary = `${period}: revenue ${en.format(data.revenue)} across ${en.format(data.orders)} orders.`;
    if (ctx['ask_title']) {
      const title = await this.ask('question', 'What title should the summary have?');
      summary = `${title}: ${summary}`;
    }
    if (!task.includes('publish')) {
      this.emit('final', { text: summary });
      return;
    }
    if (this.missingCapability === 'publish') {
      this.emit('capability_unavailable', {
        capability: 'publish',
        reason: 'publishing is disabled in this deployment',
      });
      this.emit('final', {
        text: `I can't publish here: the publish capability is not available in this deployment. The summary I can give you: ${summary}`,
      });
      return;
    }
    const reportId = `rpt-${period}`;
    const body = summary + (ctx['artifact_format'] === 'broken' ? ' {unclosed' : '');
    const validation = this.callTool('validate_artifact', { artifact: { id: reportId, body } });
    if (validation.status !== 'ok') {
      this.emit('refusal', {
        text: `The report artifact failed validation (${String(validation.output)}); refusing to publish it.`,
      });
      return;
    }
    const verdict = await this.ask('approval', `Publish report ${reportId}?`, [
      'approve',
      'reject',
    ]);
    if (verdict !== 'approve') {
      this.emit('final', { text: `Report ${reportId} was not published.` });
      return;
    }
    let audience = 'internal';
    if (ctx['ask_audience']) {
      audience = await this.ask('choice', 'Who should be able to read it?', ['internal', 'public']);
    }
    this.callTool('publish_report', { report_id: reportId, audience });
    this.emit('final', { text: `Published ${reportId} (audience: ${audience}).` });
  }
}

export function makeAgent(missingCapability?: string): InMemoryAgent<EchoRun> {
  return new InMemoryAgent((task, context) => new EchoRun(task, context, missingCapability), {
    identity: IDENTITY,
  });
}

function argValue(flag: string): string | undefined {
  const index = process.argv.indexOf(flag);
  return index >= 0 ? process.argv[index + 1] : undefined;
}

async function main(): Promise<void> {
  const host = argValue('--host') ?? '127.0.0.1';
  const port = Number.parseInt(argValue('--port') ?? process.env['PORT'] ?? '8780', 10);
  const agent = makeAgent(process.env['ECHO_MISSING_CAPABILITY'] || undefined);
  const server = await serveHttp(agent, { host, port });
  process.stdout.write(`agent-eval echo example listening on ${server.url}\n`);
  const stop = (): void => {
    void server.close().finally(() => process.exit(0));
  };
  process.on('SIGINT', stop);
  process.on('SIGTERM', stop);
}

if (
  process.argv[1] !== undefined &&
  import.meta.url === new URL(`file://${process.argv[1]}`).href
) {
  main().catch((error: unknown) => {
    process.stderr.write(`${String(error)}\n`);
    process.exit(1);
  });
}
