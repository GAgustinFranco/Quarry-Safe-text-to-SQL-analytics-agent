import type { AgentEvent, AgentStatus } from "./api/events";
import { shortNumber } from "./results";

export type StepTone = "ok" | "warn" | "error" | "info";

export interface Step {
  seq: number;
  title: string;
  tone: StepTone;
  detail?: string;
  sql?: string;
  tables?: string[];
}

const STATUS_LABELS: Record<AgentStatus, string> = {
  answered: "Answered",
  needs_clarification: "Needs clarification",
  blocked: "Blocked",
  failed: "Failed",
  error: "Error",
  rejected: "Rejected",
  awaiting_approval: "Awaiting approval",
};

export function statusLabel(status: AgentStatus): string {
  return STATUS_LABELS[status];
}

const cost = (n: number) => shortNumber(Math.round(n));

function rowsText(count: number, truncated?: string | null): string {
  const rows = `${count.toLocaleString("en-US")} ${count === 1 ? "row" : "rows"}`;
  if (!truncated) return rows;
  return `${rows}, cut at the ${truncated === "size_limit" ? "size" : "row"} limit`;
}

/** Codes from the API as words: "unknown_column" becomes "unknown column". */
const words = (code: string) => code.replaceAll("_", " ");
const withCode = (code: string | null | undefined, text: string) =>
  code ? capitalize(`${words(code)}${text && `: ${text}`}`) : text;
const capitalize = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

const DECISIONS: Record<"approve" | "edit" | "reject", string> = {
  approve: "You approved the query",
  edit: "You edited the SQL",
  reject: "You rejected the query",
};

const CHART_SOURCES: Record<string, string> = {
  rules: "Picked from the shape of the result",
  llm: "Picked by the model",
};

/** Some models put narrow spaces around numbers. In Archivo they are so thin that "from $188 in" looks like one word. */
export const readableSpaces = (text: string) => text.replace(/[\u2009\u202f]/g, "\u00a0");

/** Turn one stream event into a timeline step. */
export function toStep(event: AgentEvent): Step {
  const seq = event.seq;
  switch (event.type) {
    case "run_started":
      return { seq, title: "Run started", tone: "info" };
    case "understood":
      return event.answerable
        ? { seq, title: "Question understood", tone: "ok", detail: event.task ?? undefined }
        : {
            seq,
            title: "Needs clarification",
            tone: "warn",
            detail: event.clarification ?? undefined,
          };
    case "schema_retrieved":
      return { seq, title: "Schema retrieved", tone: "ok", tables: event.tables };
    case "sql_generated":
      return event.repair === 0
        ? { seq, title: "SQL generated", tone: "ok", sql: event.sql }
        : { seq, title: `SQL repaired (retry ${event.repair})`, tone: "warn", sql: event.sql };
    case "sql_validated":
      return event.ok
        ? { seq, title: "SQL validated", tone: "ok", detail: event.reason, sql: event.sql ?? undefined }
        : {
            seq,
            title: "Validation failed",
            tone: "error",
            detail: withCode(event.code, event.reason),
          };
    case "cost_estimated":
      return {
        seq,
        title: event.needs_approval ? "Cost above approval threshold" : "Cost estimated",
        tone: event.error ? "warn" : event.needs_approval ? "warn" : "ok",
        detail: event.error ?? (event.cost === null ? undefined : `Estimated cost ${cost(event.cost)}`),
      };
    case "approval_decided":
      return { seq, title: DECISIONS[event.decision], tone: "info", sql: event.sql ?? undefined };
    case "query_executed":
      return event.ok
        ? {
            seq,
            title: "Query executed",
            tone: "ok",
            detail: rowsText(event.row_count ?? 0, event.truncated),
          }
        : {
            seq,
            title: "Query failed",
            tone: "error",
            detail: withCode(event.code, event.error ?? "") || undefined,
          };
    case "chart_recommended":
      return { seq, title: `Chart: ${words(event.chart.type)}`, tone: "info", detail: CHART_SOURCES[event.chart.source ?? ""] };
    case "summarized":
      return { seq, title: "Summarized", tone: "ok", detail: readableSpaces(event.summary) };
    case "approval_required":
      return {
        seq,
        title: "Approval required",
        tone: "warn",
        detail: `Estimated cost ${cost(event.cost)}, threshold ${cost(event.threshold)}`,
        sql: event.sql,
      };
    case "error":
      return { seq, title: "Error", tone: "error", detail: event.message };
    case "done":
      return {
        seq,
        title: `Done: ${statusLabel(event.status)}`,
        tone: event.status === "answered" ? "ok" : event.status === "awaiting_approval" ? "warn" : "error",
      };
  }
}

/** Steps ordered by `seq`. The run's start and end are left out: the question and the answer show them. */
export function buildTimeline(events: readonly AgentEvent[]): Step[] {
  return [...events]
    .sort((a, b) => a.seq - b.seq)
    .filter((e) => e.type !== "run_started" && e.type !== "done")
    .map(toStep);
}

/** What the agent is doing now, inferred from its last finished step (the stream only reports results). */
export function currentActivity(events: readonly AgentEvent[]): string {
  const last = events.at(-1);
  switch (last?.type) {
    case undefined:
      return "Connecting";
    case "run_started":
      return "Reading the question";
    case "understood":
      return last.answerable ? "Finding the relevant tables" : "Finishing";
    case "schema_retrieved":
      return "Writing the SQL";
    case "sql_generated":
      return "Checking the SQL is safe";
    case "sql_validated":
      return last.ok ? "Estimating the cost" : "Fixing the SQL";
    case "cost_estimated":
      return last.error ? "Fixing the SQL" : last.needs_approval ? "Asking for approval" : "Running the query";
    case "approval_decided":
      return last.decision === "reject" ? "Finishing" : "Running the query";
    case "query_executed":
      return last.ok ? "Choosing a chart" : "Fixing the SQL";
    case "chart_recommended":
      return "Writing the answer";
    default:
      return "Finishing";
  }
}

/** Number of SQL repair attempts in a run. */
export function retryCount(events: readonly AgentEvent[]): number {
  return events.filter((e) => e.type === "sql_generated" && e.repair > 0).length;
}
