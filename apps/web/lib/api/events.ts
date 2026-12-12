import type { components } from "./schema";

type Schemas = components["schemas"];

/**
 * Event names of the run stream, in the order of the OpenAPI `contentSchema` union of `POST /runs`.
 * openapi-typescript does not type SSE `itemSchema`, so the union is assembled here from the generated
 * component schemas; `events.test.ts` checks it stays in sync with `openapi.json`.
 */
export const EVENT_SCHEMAS = [
  "RunStarted",
  "Understood",
  "SchemaRetrieved",
  "SqlGenerated",
  "SqlValidated",
  "CostEstimated",
  "ApprovalDecided",
  "QueryExecuted",
  "ChartRecommended",
  "Summarized",
  "ApprovalRequired",
  "RunError",
  "Done",
] as const satisfies readonly (keyof Schemas)[];

export type AgentEvent = Schemas[(typeof EVENT_SCHEMAS)[number]];
export type AgentEventType = AgentEvent["type"];
export type AgentStatus = Schemas["AgentStatus"];

const EVENT_TYPES: ReadonlySet<string> = new Set<AgentEventType>([
  "run_started",
  "understood",
  "schema_retrieved",
  "sql_generated",
  "sql_validated",
  "cost_estimated",
  "approval_decided",
  "query_executed",
  "chart_recommended",
  "summarized",
  "approval_required",
  "error",
  "done",
] satisfies AgentEventType[]);

/** Parse one SSE `data` payload; unknown or malformed events return null (forward compatible). */
export function parseEvent(data: string): AgentEvent | null {
  let value: unknown;
  try {
    value = JSON.parse(data);
  } catch {
    return null;
  }
  if (typeof value !== "object" || value === null) return null;
  const { type, seq } = value as { type?: unknown; seq?: unknown };
  if (typeof type !== "string" || !EVENT_TYPES.has(type) || typeof seq !== "number") return null;
  return value as AgentEvent;
}

/**
 * Read a `text/event-stream` body (from a POST, which EventSource cannot do) and yield agent events.
 * The API sends only `data:` lines; comments and other fields are ignored.
 */
export async function* readEventStream(
  body: ReadableStream<Uint8Array>,
): AsyncGenerator<AgentEvent> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let data: string[] = [];
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split(/\r\n|\r|\n/);
      buffer = lines.pop() ?? "";
      for (const line of lines) {
        if (line === "") {
          const event = data.length ? parseEvent(data.join("\n")) : null;
          data = [];
          if (event) yield event;
        } else if (line.startsWith("data:")) {
          data.push(line.slice(line.startsWith("data: ") ? 6 : 5));
        }
      }
    }
    if (buffer.startsWith("data:")) data.push(buffer.slice(buffer.startsWith("data: ") ? 6 : 5));
    const last = data.length ? parseEvent(data.join("\n")) : null;
    if (last) yield last;
  } finally {
    reader.releaseLock();
  }
}
