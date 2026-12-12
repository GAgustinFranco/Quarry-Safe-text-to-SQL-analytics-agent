import type { AgentEvent, AgentStatus } from "./api/events";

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
            detail: event.code ? `${event.code}: ${event.reason}` : event.reason,
          };
    case "cost_estimated":
      return {
        seq,
        title: event.needs_approval ? "Cost above approval threshold" : "Cost estimated",
        tone: event.error ? "warn" : event.needs_approval ? "warn" : "ok",
        detail: event.error ?? (event.cost === null ? undefined : `EXPLAIN cost ${event.cost}`),
      };
    case "approval_decided":
      return { seq, title: `Approval: ${event.decision}`, tone: "info", sql: event.sql ?? undefined };
    case "query_executed":
      return event.ok
        ? {
            seq,
            title: "Query executed",
            tone: "ok",
            detail: [`${event.row_count ?? 0} rows`, event.truncated].filter(Boolean).join(" · "),
          }
        : {
            seq,
            title: "Query failed",
            tone: "error",
            detail: event.code ? `${event.code}: ${event.error ?? ""}` : (event.error ?? undefined),
          };
    case "chart_recommended":
      return { seq, title: `Chart: ${event.chart.type}`, tone: "info", detail: `source ${event.chart.source}` };
    case "summarized":
      return { seq, title: "Summarized", tone: "ok", detail: event.summary };
    case "approval_required":
      return {
        seq,
        title: "Approval required",
        tone: "warn",
        detail: `Cost ${event.cost} exceeds threshold ${event.threshold}`,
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

/** Steps ordered by `seq`. */
export function buildTimeline(events: readonly AgentEvent[]): Step[] {
  return [...events].sort((a, b) => a.seq - b.seq).map(toStep);
}

/** Number of SQL repair attempts in a run. */
export function retryCount(events: readonly AgentEvent[]): number {
  return events.filter((e) => e.type === "sql_generated" && e.repair > 0).length;
}
