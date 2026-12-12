import { describe, expect, it } from "vitest";

import type { AgentEvent } from "./api/events";
import { buildTimeline, retryCount } from "./timeline";

const run: AgentEvent[] = [
  { type: "sql_generated", seq: 3, repair: 0, sql: "SELECT bad" },
  { type: "run_started", seq: 1, run_id: "r" },
  { type: "schema_retrieved", seq: 2, tables: ["sales.orders"] },
  { type: "sql_validated", seq: 4, ok: false, code: "unknown_table", reason: "no such table" },
  { type: "sql_generated", seq: 5, repair: 1, sql: "SELECT 1" },
  { type: "sql_validated", seq: 6, ok: true, reason: "ok", sql: "SELECT 1 LIMIT 100" },
  { type: "query_executed", seq: 7, ok: true, row_count: 1, columns: ["?column?"] },
  { type: "done", seq: 8, run_id: "r", status: "answered", summary: "One row." },
];

describe("buildTimeline", () => {
  it("orders by seq and shows schema, SQL, validation and retries", () => {
    const steps = buildTimeline(run);
    expect(steps.map((s) => s.title)).toEqual([
      "Run started",
      "Schema retrieved",
      "SQL generated",
      "Validation failed",
      "SQL repaired (retry 1)",
      "SQL validated",
      "Query executed",
      "Done: Answered",
    ]);
    expect(steps[1].tables).toEqual(["sales.orders"]);
    expect(steps[3]).toMatchObject({ tone: "error", detail: "unknown_table: no such table" });
    expect(steps[5].sql).toBe("SELECT 1 LIMIT 100");
    expect(steps[6].detail).toBe("1 rows");
    expect(steps[7].tone).toBe("ok");
  });

  it("flags approval and errors", () => {
    const steps = buildTimeline([
      { type: "approval_required", seq: 1, run_id: "r", sql: "SELECT *", cost: 9e5, threshold: 1e5 },
      { type: "error", seq: 2, code: "provider_error", message: "rate limited" },
      { type: "done", seq: 3, run_id: "r", status: "error" },
    ]);
    expect(steps.map((s) => s.tone)).toEqual(["warn", "error", "error"]);
    expect(steps[0].sql).toBe("SELECT *");
  });
});

describe("retryCount", () => {
  it("counts repairs only", () => {
    expect(retryCount(run)).toBe(1);
    expect(retryCount([])).toBe(0);
  });
});
