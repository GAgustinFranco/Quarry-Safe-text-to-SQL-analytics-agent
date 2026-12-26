import type { AgentEvent } from "./api/events";
import type { components } from "./api/schema";

export type ChartSpec = components["schemas"]["ChartSpec"];
export type DoneEvent = Extract<AgentEvent, { type: "done" }>;
export type ApprovalRequiredEvent = Extract<AgentEvent, { type: "approval_required" }>;
export type Cell = unknown;
export type Datum = Record<string, string | number | null>;

/** The latest `done` of a turn: an approval stream adds a second one after `awaiting_approval`. */
export function lastDone(events: readonly AgentEvent[]): DoneEvent | undefined {
  return events.findLast((e): e is DoneEvent => e.type === "done");
}

/** The approval request a turn is waiting on, if its latest `done` is `awaiting_approval`. */
export function pendingApproval(events: readonly AgentEvent[]): ApprovalRequiredEvent | undefined {
  if (lastDone(events)?.status !== "awaiting_approval") return undefined;
  return events.findLast((e): e is ApprovalRequiredEvent => e.type === "approval_required");
}

/**
 * Highest `seq` of a turn. Each stream counts `seq` from 1 and the timeline orders steps by `seq`, so a
 * follow-up stream (approval) is shifted past it with `shiftSeq`.
 */
export function maxSeq(events: readonly AgentEvent[]): number {
  return events.reduce((max, e) => Math.max(max, e.seq), 0);
}

export function shiftSeq(event: AgentEvent, offset: number): AgentEvent {
  return { ...event, seq: event.seq + offset };
}

/** The `error` event of a run that ended without `done` (e.g. an unexpected failure). */
export function runError(events: readonly AgentEvent[]): Extract<AgentEvent, { type: "error" }> | undefined {
  return events.findLast((e): e is Extract<AgentEvent, { type: "error" }> => e.type === "error");
}

/** Numeric value of a cell: numbers, and numeric strings (the API sends Decimals as strings). */
export function toNumber(value: Cell): number | null {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value !== "string" || value.trim() === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

export function formatCell(value: Cell): string {
  if (value === null || value === undefined) return "NULL";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

/** Whether every non-null value of a column is numeric (right-aligned in the table). */
export function isNumericColumn(rows: readonly Cell[][], index: number): boolean {
  const present = rows.map((r) => r[index]).filter((v) => v !== null && v !== undefined);
  return present.length > 0 && present.every((v) => toNumber(v) !== null);
}

const FORMULA_START = /^[=+\-@\t\r]/;

/** One CSV field (RFC 4180). Text that a spreadsheet would run as a formula is prefixed with `'`. */
function csvField(value: Cell): string {
  if (value === null || value === undefined) return "";
  let text = typeof value === "object" ? JSON.stringify(value) : String(value);
  if (FORMULA_START.test(text) && toNumber(text) === null) text = `'${text}`;
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

/** Result rows as CSV text. Data values are untrusted, hence the formula-injection guard. */
export function toCsv(columns: readonly string[], rows: readonly Cell[][]): string {
  return [columns, ...rows].map((row) => row.map(csvField).join(",")).join("\r\n") + "\r\n";
}

/** Categorical palette slots; more series than this falls back to the table (no cycled hues). */
export const MAX_SERIES = 8;

export type ChartModel =
  | { kind: "single_value"; label: string; value: string }
  | { kind: "line" | "bar"; x: string; keys: string[]; data: Datum[] }
  | { kind: "histogram"; keys: ["count"]; data: Datum[] }
  | { kind: "scatter"; x: string; y: string; data: Datum[] };

/**
 * Turn the chart spec and result rows into what Recharts draws, or null when the spec does not fit
 * the data (then the table alone is shown). Series values become one numeric key per series.
 */
export function buildChart(spec: ChartSpec | null | undefined, columns: readonly string[], rows: readonly Cell[][]): ChartModel | null {
  if (!spec || spec.type === "table" || rows.length === 0) return null;
  const col = (name: string | null | undefined) => (name ? columns.indexOf(name) : -1);
  const xi = col(spec.x);
  const ys = (spec.y ?? []).map((name) => ({ name, i: col(name) }));
  if (ys.some((y) => y.i < 0)) return null;

  switch (spec.type) {
    case "single_value": {
      const [y] = ys;
      const n = toNumber(rows[0][y.i]);
      const value = n === null ? formatCell(rows[0][y.i]) : n.toLocaleString("en-US", { maximumFractionDigits: 2 });
      return { kind: "single_value", label: y.name, value };
    }
    case "histogram": {
      if (xi < 0) return null;
      const values = rows.map((r) => toNumber(r[xi])).filter((v): v is number => v !== null);
      return values.length ? { kind: "histogram", keys: ["count"], data: histogram(values) } : null;
    }
    case "scatter": {
      if (xi < 0) return null;
      const [y] = ys;
      const data = rows
        .map((r) => ({ [spec.x as string]: toNumber(r[xi]), [y.name]: toNumber(r[y.i]) }))
        .filter((d) => d[spec.x as string] !== null && d[y.name] !== null);
      return data.length ? { kind: "scatter", x: spec.x as string, y: y.name, data } : null;
    }
    case "line":
    case "bar": {
      if (xi < 0) return null;
      const x = spec.x as string;
      const si = col(spec.series);
      if (si >= 0) {
        const model = pivot(spec.type, x, xi, si, ys[0].i, rows);
        return model.keys.length <= MAX_SERIES ? model : null;
      }
      if (ys.length > MAX_SERIES) return null;
      const data = rows.map((r) => {
        const d: Datum = { [x]: formatCell(r[xi]) };
        for (const y of ys) d[y.name] = toNumber(r[y.i]);
        return d;
      });
      return { kind: spec.type, x, keys: ys.map((y) => y.name), data };
    }
  }
}

function pivot(
  kind: "line" | "bar",
  x: string,
  xi: number,
  si: number,
  yi: number,
  rows: readonly Cell[][],
): Extract<ChartModel, { kind: "line" | "bar" }> {
  const byX = new Map<string, Datum>();
  const keys: string[] = [];
  for (const r of rows) {
    const xv = formatCell(r[xi]);
    const key = formatCell(r[si]);
    if (!keys.includes(key)) keys.push(key);
    const d = byX.get(xv) ?? { [x]: xv };
    d[key] = toNumber(r[yi]);
    byX.set(xv, d);
  }
  return { kind, x, keys, data: [...byX.values()] };
}

/** Equal-width bins (Sturges' rule, at most 30) labelled by their range. */
export function histogram(values: readonly number[]): Datum[] {
  const min = Math.min(...values);
  const max = Math.max(...values);
  if (min === max) return [{ bin: String(min), count: values.length }];
  const bins = Math.min(30, Math.ceil(Math.log2(values.length)) + 1);
  const width = (max - min) / bins;
  const counts = new Array<number>(bins).fill(0);
  for (const v of values) counts[Math.min(bins - 1, Math.floor((v - min) / width))] += 1;
  const fmt = (n: number) => Number(n.toPrecision(4)).toString();
  return counts.map((count, i) => ({ bin: `${fmt(min + i * width)}–${fmt(min + (i + 1) * width)}`, count }));
}

const RERUN_PREFIX = "Run exactly this SQL query and summarize the result:\n";

/** Follow-up question that asks the agent to run user-edited SQL through the full safety path. */
export function rerunQuestion(sql: string): string {
  return RERUN_PREFIX + sql.trim();
}

/** The SQL inside a question made by `rerunQuestion`, so the chat can show it as code. */
export function rerunSql(question: string): string | undefined {
  return question.startsWith(RERUN_PREFIX) ? question.slice(RERUN_PREFIX.length) : undefined;
}
