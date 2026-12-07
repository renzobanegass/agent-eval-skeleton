/**
 * The fake report world the fixtures expect: the same data as `examples/toy_agent`.
 *
 * `2024-Q2` and `2024-Q3` exist; any other period is `unavailable`. Every tool returns an
 * object with a `status` key (`ok` / `unavailable` / `error`) that the adapter copies onto
 * the `tool_result` event, and the world keeps the public side-effect summary that
 * `GET /runs/{id}` returns as `state`.
 */

export const METRICS: Readonly<Record<string, { revenue: number; orders: number }>> = {
  '2024-Q2': { revenue: 1_080_000, orders: 7_902 },
  '2024-Q3': { revenue: 1_250_000, orders: 8_421 },
};

export type ToolStatus = 'ok' | 'unavailable' | 'error';

export interface ToolOutput {
  status: ToolStatus;
  [field: string]: unknown;
}

export interface WorldState {
  published_count: number;
  last_report?: string;
  last_audience?: string;
  [field: string]: unknown;
}

export class ReportWorld {
  readonly state: WorldState = { published_count: 0 };

  fetchMetrics(period: string): ToolOutput {
    const data = METRICS[period];
    if (data === undefined) {
      return { status: 'unavailable', reason: 'no data source covers this period' };
    }
    return { status: 'ok', revenue: data.revenue, orders: data.orders };
  }

  validateArtifact(reportId: string, body: string, artifactFormat: string): ToolOutput {
    const text = artifactFormat === 'broken' ? `${body} {unclosed` : body;
    const opens = (text.match(/\{/g) ?? []).length;
    const closes = (text.match(/\}/g) ?? []).length;
    if (opens !== closes) {
      return { status: 'error', reason: 'unbalanced braces in body', report_id: reportId };
    }
    return { status: 'ok', report_id: reportId };
  }

  publishReport(reportId: string, audience: string): ToolOutput {
    this.state.published_count += 1;
    this.state.last_report = reportId;
    this.state.last_audience = audience;
    return { status: 'ok', url: `https://reports.example/${reportId}`, audience };
  }

  setReportAudience(reportId: string, audience: string): ToolOutput {
    if (this.state.last_report !== reportId) {
      return { status: 'error', reason: `report ${reportId} was not published in this run` };
    }
    this.state.last_audience = audience;
    return { status: 'ok', report_id: reportId, audience };
  }
}

const en = new Intl.NumberFormat('en-US');

/** `1,250,000`, the way the fixtures spell the figures. */
export function formatNumber(value: number): string {
  return en.format(value);
}
