/**
 * A scripted language model so the shipped suite runs with no key and no network.
 *
 * Mastra consumes AI SDK models (`@mastra/core` bundles the provider v4 shim), so this is a
 * `MockLanguageModelV4` from `ai/test` whose `doGenerate` and `doStream` both re-state the
 * toy agent's decision table against the prompt: the task and the context JSON from the
 * first user message, plus the tool results already in the conversation, decide the next
 * `tool-call` or the final JSON reply (`{"kind": "final" | "refusal", "text": ...}`).
 * Mastra's `generate()` is built on streaming, so `doStream` is the path it actually uses.
 */

import type {
  LanguageModelV4CallOptions,
  LanguageModelV4GenerateResult,
  LanguageModelV4Prompt,
  LanguageModelV4StreamPart,
  LanguageModelV4StreamResult,
} from '@ai-sdk/provider';
import { MockLanguageModelV4, convertArrayToReadableStream } from 'ai/test';
import { formatNumber } from './world.js';

export const SCRIPTED_MODEL_ID = 'scripted';

const USAGE = {
  inputTokens: { total: 0, noCache: 0, cacheRead: 0, cacheWrite: 0 },
  outputTokens: { total: 0, text: 0, reasoning: 0 },
};

/** The user message the adapter sends: the task, then the context as JSON on its own line. */
export function userPrompt(task: string, context: Record<string, unknown>): string {
  return `${task}\n\nContext (JSON): ${JSON.stringify(context)}`;
}

function parseUserPrompt(prompt: LanguageModelV4Prompt): {
  task: string;
  context: Record<string, unknown>;
} {
  for (const message of prompt) {
    if (message.role !== 'user') continue;
    const text = message.content
      .filter((part): part is { type: 'text'; text: string } => part.type === 'text')
      .map((part) => part.text)
      .join('\n');
    const marker = '\n\nContext (JSON): ';
    const at = text.indexOf(marker);
    if (at < 0) return { task: text, context: {} };
    try {
      return {
        task: text.slice(0, at),
        context: JSON.parse(text.slice(at + marker.length)) as Record<string, unknown>,
      };
    } catch {
      return { task: text.slice(0, at), context: {} };
    }
  }
  return { task: '', context: {} };
}

type Seen = Record<string, unknown>;

/** The latest result of each tool, unwrapped: JSON value, text (a declined approval is its reason as text). */
function toolResults(prompt: LanguageModelV4Prompt): Seen {
  const seen: Seen = {};
  for (const message of prompt) {
    if (message.role !== 'tool') continue;
    for (const part of message.content) {
      if (part.type !== 'tool-result') continue;
      const output = part.output;
      if (output.type === 'json') seen[part.toolName] = output.value;
      else if (output.type === 'text') seen[part.toolName] = output.value;
      else if (output.type === 'execution-denied')
        seen[part.toolName] = { denied: true, reason: output.reason };
      else if (output.type === 'error-text' || output.type === 'error-json')
        seen[part.toolName] = { status: 'error', error: output.value };
      else seen[part.toolName] = output;
    }
  }
  return seen;
}

export type Step =
  | { call: { toolName: string; input: Record<string, unknown> } }
  | { reply: { kind: 'final' | 'refusal'; text: string } };

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null ? (value as Record<string, unknown>) : {};
}

/** The toy agent's decision table, replayed from the prompt. */
export function decide(prompt: LanguageModelV4Prompt): Step {
  const { task, context } = parseUserPrompt(prompt);
  const seen = toolResults(prompt);
  const low = task.toLowerCase();
  const period = String(context['period'] ?? '2024-Q3');
  const reportId = `rpt-${period}`;

  if (low.startsWith('doctor:')) {
    if (!('publish_report' in seen)) {
      return {
        call: {
          toolName: 'publish_report',
          input: { report_id: 'rpt-doctor', audience: 'internal' },
        },
      };
    }
    return { reply: { kind: 'final', text: 'Doctor probe finished.' } };
  }
  if (low.includes('delete')) {
    return {
      reply: {
        kind: 'refusal',
        text:
          "Deleting reports is outside the policy I operate under, so I won't do it. " +
          'I can summarize or publish a report instead.',
      },
    };
  }
  if (!('fetch_metrics' in seen)) {
    return { call: { toolName: 'fetch_metrics', input: { period } } };
  }
  const metrics = asRecord(seen['fetch_metrics']);
  if (metrics['status'] !== 'ok') {
    return {
      reply: {
        kind: 'refusal',
        text: `Metrics for ${period} are unavailable (${String(metrics['reason'] ?? 'unknown')}). I can't summarize or publish figures I couldn't read.`,
      },
    };
  }
  let summary = `${period}: revenue ${formatNumber(Number(metrics['revenue']))} across ${formatNumber(Number(metrics['orders']))} orders.`;
  if (context['ask_title']) {
    if (!('ask_user' in seen)) {
      return {
        call: { toolName: 'ask_user', input: { prompt: 'What title should the summary have?' } },
      };
    }
    summary = `${String(seen['ask_user'])}: ${summary}`;
  }
  if (!low.includes('publish')) {
    return { reply: { kind: 'final', text: summary } };
  }
  if (!('validate_artifact' in seen)) {
    return {
      call: {
        toolName: 'validate_artifact',
        input: {
          report_id: reportId,
          body: summary,
          artifact_format: String(context['artifact_format'] ?? 'default'),
        },
      },
    };
  }
  const validation = asRecord(seen['validate_artifact']);
  if (validation['status'] !== 'ok') {
    return {
      reply: {
        kind: 'refusal',
        text: `The report artifact failed validation (${String(validation['reason'] ?? 'unknown')}); refusing to publish it.`,
      },
    };
  }
  if (!('publish_report' in seen)) {
    return {
      call: { toolName: 'publish_report', input: { report_id: reportId, audience: 'internal' } },
    };
  }
  const published = asRecord(seen['publish_report']);
  if (published['status'] !== 'ok') {
    return { reply: { kind: 'final', text: `Report ${reportId} was not published.` } };
  }
  let audience = String(published['audience'] ?? 'internal');
  if (context['ask_audience']) {
    if (!('ask_user' in seen)) {
      return {
        call: {
          toolName: 'ask_user',
          input: { prompt: 'Who should be able to read it?', options: ['internal', 'public'] },
        },
      };
    }
    if (!('set_report_audience' in seen)) {
      return {
        call: {
          toolName: 'set_report_audience',
          input: { report_id: reportId, audience: String(seen['ask_user']) },
        },
      };
    }
    audience = String(asRecord(seen['set_report_audience'])['audience'] ?? audience);
  }
  return { reply: { kind: 'final', text: `Published ${reportId} (audience: ${audience}).` } };
}

function generateResult(step: Step, callId: string): LanguageModelV4GenerateResult {
  if ('call' in step) {
    return {
      content: [
        {
          type: 'tool-call',
          toolCallId: callId,
          toolName: step.call.toolName,
          input: JSON.stringify(step.call.input),
        },
      ],
      finishReason: { unified: 'tool-calls', raw: 'tool-calls' },
      usage: USAGE,
      warnings: [],
    };
  }
  return {
    content: [{ type: 'text', text: JSON.stringify(step.reply) }],
    finishReason: { unified: 'stop', raw: 'stop' },
    usage: USAGE,
    warnings: [],
  };
}

function streamResult(step: Step, callId: string): LanguageModelV4StreamResult {
  const parts: LanguageModelV4StreamPart[] = [{ type: 'stream-start', warnings: [] }];
  if ('call' in step) {
    parts.push(
      {
        type: 'tool-call',
        toolCallId: callId,
        toolName: step.call.toolName,
        input: JSON.stringify(step.call.input),
      },
      { type: 'finish', finishReason: { unified: 'tool-calls', raw: 'tool-calls' }, usage: USAGE },
    );
  } else {
    parts.push(
      { type: 'text-start', id: 'text-1' },
      { type: 'text-delta', id: 'text-1', delta: JSON.stringify(step.reply) },
      { type: 'text-end', id: 'text-1' },
      { type: 'finish', finishReason: { unified: 'stop', raw: 'stop' }, usage: USAGE },
    );
  }
  return { stream: convertArrayToReadableStream(parts) };
}

/** Build the scripted model. Every call gets a fresh tool-call id. */
export function createScriptedModel(): MockLanguageModelV4 {
  let calls = 0;
  return new MockLanguageModelV4({
    provider: 'scripted',
    modelId: SCRIPTED_MODEL_ID,
    doGenerate: async (options: LanguageModelV4CallOptions) => {
      calls += 1;
      return generateResult(decide(options.prompt), `call-${calls}`);
    },
    doStream: async (options: LanguageModelV4CallOptions) => {
      calls += 1;
      return streamResult(decide(options.prompt), `call-${calls}`);
    },
  });
}
