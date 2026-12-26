import type { AgentEvent } from "./api/events";
import type { components } from "./api/schema";

export type ChartSpec = components["schemas"]["ChartSpec"];
export type DoneEvent = Extract<AgentEvent, { type: "done" }>;
export type ApprovalRequiredEvent = Extract<AgentEvent, { type: "approval_required" }>;
export type Cell = unknown;

/**
 * The `done` that ended a turn. Only the last event counts: a paused run has a `done` in the middle, and
 * the stream of the decision can break after it.
 */
export function lastDone(events: readonly AgentEvent[]): DoneEvent | undefined {
  const last = events.at(-1);
  return last?.type === "done" ? last : undefined;
}

/** The latest approval request of a turn, decided or not. */
export function approvalRequest(events: readonly AgentEvent[]): ApprovalRequiredEvent | undefined {
  return events.findLast((e): e is ApprovalRequiredEvent => e.type === "approval_required");
}

/** The approval request a turn is waiting on, if it ended with `awaiting_approval`. */
export function pendingApproval(events: readonly AgentEvent[]): ApprovalRequiredEvent | undefined {
  if (lastDone(events)?.status !== "awaiting_approval") return undefined;
  return approvalRequest(events);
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

const ISO_DATE = /^(\d{4})-(\d\d)(?:-(\d\d)(?:[T ](\d\d:\d\d)(:\d\d)?(?:\.\d+)?(?:Z|[+-]\d\d(?::?\d\d)?)?)?)?$/;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** ISO dates split by hand: `new Date` would move them to the reader's time zone. */
function dateParts(values: readonly Cell[]): (RegExpExecArray | null)[] | null {
  const parts = values.map((v) => (typeof v === "string" ? ISO_DATE.exec(v) : null));
  const valid = values.every((v, i) => v === null || v === undefined || (parts[i] !== null && MONTHS[Number(parts[i][2]) - 1]));
  return valid && parts.some(Boolean) ? parts : null;
}

const isMidnight = (p: RegExpExecArray | null) => !p || ((p[4] ?? "00:00") === "00:00" && (p[5] ?? ":00") === ":00");

/** Digits grouped by thousands without going through a float, so long decimals keep every digit. */
export function groupDigits(value: string | number): string {
  const match = /^([+-]?)(0|[1-9]\d*)(\.\d+)?$/.exec(String(value));
  if (!match) return String(value);
  return match[1] + match[2].replace(/\B(?=(\d{3})+$)/g, ",") + (match[3] ?? "");
}

/** Columns whose numbers are names: `customer_id`, `customerId`, `year`. */
const isLabelColumn = (name: string) => /(^|[_\s])(id|year|code|zip|postcode|phone)$/i.test(name) || /[a-z]Id$/.test(name);
const MAX_DECIMALS = 4;

function formatNumeric(value: Cell, grouped: boolean): string {
  const text = String(value).trim();
  const n = Number(text);
  if (n === 0) return "0";
  const decimals = /^[+-]?\d+\.(\d+)$/.exec(text)?.[1].length ?? 0;
  if (decimals <= MAX_DECIMALS || Math.abs(n) >= 1e11) return grouped ? groupDigits(text) : text;
  if (Math.abs(n) < 1) return String(Number(n.toPrecision(MAX_DECIMALS)));
  return grouped ? groupDigits(n.toFixed(MAX_DECIMALS)) : n.toFixed(MAX_DECIMALS);
}

/**
 * How the table shows one column. Identifiers, years and small integers keep their digits as they are;
 * other numbers get thousands separators and at most four decimals; dates at midnight lose the time.
 */
export function columnFormatter(name: string, rows: readonly Cell[][], index: number): (value: Cell) => string {
  const values = rows.map((r) => r[index]).filter((v) => v !== null && v !== undefined);
  if (isNumericColumn(rows, index)) {
    const small = values.every((v) => Number.isInteger(toNumber(v)) && Math.abs(toNumber(v) ?? 0) < 10_000);
    const grouped = !small && !isLabelColumn(name);
    // "007" is a code, not a number.
    if (values.some((v) => /^[+-]?0\d/.test(String(v)))) return formatCell;
    return (v) => (v === null || v === undefined ? "NULL" : formatNumeric(v, grouped));
  }
  const dates = dateParts(values);
  if (dates) {
    const dateOnly = dates.every(isMidnight);
    return (v) => (typeof v !== "string" ? formatCell(v) : dateOnly ? v.slice(0, 10) : v.replace("T", " "));
  }
  return formatCell;
}

/** Axis labels: "Jan 2024" when every date starts a month, "2024" when every one starts a year. */
function axisLabels(values: readonly Cell[]): { labels: string[]; dates: boolean } {
  const parts = dateParts(values);
  if (!parts) return { labels: values.map(formatCell), dates: false };
  const present = parts.filter((p) => p !== null);
  const midnight = present.every(isMidnight);
  const monthly = midnight && present.every((p) => (p[3] ?? "01") === "01");
  const yearly = monthly && present.every((p) => p[2] === "01") && new Set(present.map((p) => p[1])).size > 1;
  const labels = parts.map((p) => {
    if (!p) return "NULL";
    const month = MONTHS[Number(p[2]) - 1];
    if (yearly) return p[1];
    if (monthly) return `${month} ${p[1]}`;
    const day = `${month} ${Number(p[3])}, ${p[1]}`;
    return midnight ? day : `${day} ${p[4]}${p[5] ?? ""}`;
  });
  return { labels, dates: true };
}

/** Number for an axis tick or a bar label. `compact` is decided per chart, so one axis has one style. */
export function shortNumber(n: number, compact = false): string {
  const size = Math.abs(n);
  if (size >= 1e15) return n.toExponential(2);
  if (size > 0 && size < 1) return n.toLocaleString("en-US", { maximumSignificantDigits: 3 });
  return n.toLocaleString("en-US", { maximumFractionDigits: 2, ...(compact && { notation: "compact" }) });
}

/** Categorical palette slots; more series than this falls back to the table (no cycled hues). */
export const MAX_SERIES = 8;
/** More bars than this are unreadable: dates become a line, categories fall back to the table. */
export const MAX_BARS = 60;
/** Measures on one axis; past this ratio the small one looks like zero, so each gets its own panel. */
const MAX_SCALE_RATIO = 10;

/**
 * One x position. Values sit in an array, in the order of `names`: names come from the data, so they
 * must never be object keys (a series called like the x column would overwrite it).
 */
export type Datum = { x: string; v: (number | null)[] };

export type ChartModel =
  | { kind: "single_value"; label: string; value: string; context: { label: string; value: string }[] }
  | {
      kind: "line" | "bar";
      x: string;
      /** Shown above the chart; null when the legend already names the measures. */
      title: string | null;
      names: string[];
      /** Indexes of `names` drawn together: one panel, or one per measure when their scales differ. */
      panels: number[][];
      horizontal: boolean;
      data: Datum[];
    }
  | { kind: "histogram"; x: string; data: Datum[] }
  | { kind: "scatter"; x: string; y: string; data: { x: number; y: number }[] };

/**
 * Turn the chart spec and result rows into what Recharts draws, or null when the spec does not fit
 * the data (then the table alone is shown). Series values become one entry of `names` per series.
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
      const cell = rows[0][y.i];
      const text = columnFormatter(y.name, rows, y.i)(cell);
      const value = (cell ?? null) === null ? "No value" : isLabelColumn(y.name) ? text : groupDigits(text);
      const context = columns.flatMap((label, i) =>
        i === y.i ? [] : [{ label, value: columnFormatter(label, rows, i)(rows[0][i]) }],
      );
      return { kind: "single_value", label: y.name, value, context };
    }
    case "histogram": {
      if (xi < 0) return null;
      const values = rows.map((r) => toNumber(r[xi])).filter((v): v is number => v !== null);
      return values.length ? { kind: "histogram", x: spec.x as string, data: histogram(values) } : null;
    }
    case "scatter": {
      if (xi < 0) return null;
      const [y] = ys;
      const data = rows.flatMap((r) => {
        const point = { x: toNumber(r[xi]), y: toNumber(r[y.i]) };
        return point.x === null || point.y === null ? [] : [{ x: point.x, y: point.y }];
      });
      return data.length ? { kind: "scatter", x: spec.x as string, y: y.name, data } : null;
    }
    case "line":
    case "bar": {
      if (xi < 0) return null;
      const x = spec.x as string;
      const si = col(spec.series);
      const { labels, dates } = axisLabels(rows.map((r) => r[xi]));
      const { names, data } =
        si >= 0
          ? pivot(labels, rows.map((r) => formatCell(r[si])), rows.map((r) => toNumber(r[ys[0].i])))
          : { names: ys.map((y) => y.name), data: rows.map((r, i) => ({ x: labels[i], v: ys.map((y) => toNumber(r[y.i])) })) };
      if (names.length > MAX_SERIES || data.every((d) => d.v.every((v) => v === null))) return null;
      const tooMany = spec.type === "bar" && data.length * names.length > MAX_BARS;
      if (tooMany && !dates) return null;
      const kind = tooMany ? "line" : spec.type;
      const panels = si >= 0 ? [names.map((_, i) => i)] : scalePanels(names.length, data);
      const title = si >= 0 ? `${ys[0].name} by ${spec.series}` : names.length === 1 ? names[0] : null;
      const horizontal =
        kind === "bar" && !dates && (names.length === 1 || data.length > 8 || data.some((d) => d.x.length > 10));
      return { kind, x, title, names, panels, horizontal, data };
    }
  }
}

function pivot(xs: readonly string[], series: readonly string[], values: readonly (number | null)[]) {
  const names = [...new Set(series)];
  const slot = new Map(names.map((name, i) => [name, i]));
  const byX = new Map<string, Datum>();
  xs.forEach((x, r) => {
    const d = byX.get(x) ?? { x, v: names.map(() => null) };
    d.v[slot.get(series[r]) as number] = values[r];
    byX.set(x, d);
  });
  return { names, data: [...byX.values()] };
}

function scalePanels(count: number, data: readonly Datum[]): number[][] {
  const indexes = Array.from({ length: count }, (_, i) => i);
  const peaks = indexes.map((i) => data.reduce((max, d) => Math.max(max, Math.abs(d.v[i] ?? 0)), 0)).filter((p) => p > 0);
  const together = Math.max(...peaks) <= MAX_SCALE_RATIO * Math.min(...peaks);
  return together ? [indexes] : indexes.map((i) => [i]);
}

/** Equal-width bins (Sturges' rule, at most 30) labelled by their range. */
export function histogram(values: readonly number[]): Datum[] {
  const min = values.reduce((a, b) => Math.min(a, b));
  const max = values.reduce((a, b) => Math.max(a, b));
  const fmt = (n: number) => shortNumber(Number(n.toPrecision(4)), Math.max(Math.abs(min), Math.abs(max)) >= 10_000);
  if (min === max) return [{ x: fmt(min), v: [values.length] }];
  const bins = Math.min(30, Math.ceil(Math.log2(values.length)) + 1);
  const width = (max - min) / bins;
  const counts = new Array<number>(bins).fill(0);
  for (const v of values) counts[Math.min(bins - 1, Math.floor((v - min) / width))] += 1;
  return counts.map((count, i) => ({ x: `${fmt(min + i * width)} to ${fmt(min + (i + 1) * width)}`, v: [count] }));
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
