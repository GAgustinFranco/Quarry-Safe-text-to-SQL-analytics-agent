import { describe, expect, it } from "vitest";

import type { AgentEvent } from "./api/events";
import { buildTimeline, currentActivity, retryCount } from "./timeline";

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
      "Schema retrieved",
      "SQL generated",
      "Validation failed",
      "SQL repaired (retry 1)",
      "SQL validated",
      "Query executed",
    ]);
    expect(steps[0].tables).toEqual(["sales.orders"]);
    expect(steps[2]).toMatchObject({ tone: "error", detail: "Unknown table: no such table" });
    expect(steps[4].sql).toBe("SELECT 1 LIMIT 100");
    expect(steps[5].detail).toBe("1 row");
  });

  it("flags approval and errors", () => {
    const steps = buildTimeline([
      { type: "approval_required", seq: 1, run_id: "r", sql: "SELECT *", cost: 9e5, threshold: 1e5 },
      { type: "error", seq: 2, code: "provider_error", message: "rate limited" },
      { type: "done", seq: 3, run_id: "r", status: "error" },
    ]);
    expect(steps.map((s) => s.tone)).toEqual(["warn", "error"]);
    expect(steps[0].sql).toBe("SELECT *");
  });

  it("widens the narrow spaces that models write around numbers", () => {
    const [step] = buildTimeline([{ type: "summarized", seq: 1, summary: "from\u202f$188\u2009in" }]);
    expect(step.detail).toBe("from\u00a0$188\u00a0in");
  });

  it("writes numbers and API codes for people", () => {
    const steps = buildTimeline([
      { type: "approval_required", seq: 1, run_id: "r", sql: "SELECT *", cost: 182340.5, threshold: 50000 },
      { type: "query_executed", seq: 2, ok: true, row_count: 1000, truncated: "row_limit" },
      { type: "chart_recommended", seq: 3, chart: { type: "single_value", source: "rules" } },
    ]);
    expect(steps.map((s) => s.detail)).toEqual([
      "Estimated cost 182,341, threshold 50,000",
      "1,000 rows, cut at the row limit",
      "Picked from the shape of the result",
    ]);
    expect(steps[2].title).toBe("Chart: single value");
  });
});

describe("retryCount", () => {
  it("counts repairs only", () => {
    expect(retryCount(run)).toBe(1);
    expect(retryCount([])).toBe(0);
  });
});

describe("currentActivity", () => {
  it("names the step that follows the last event", () => {
    expect(run.toSorted((a, b) => a.seq - b.seq).map((_, i, all) => currentActivity(all.slice(0, i)))).toEqual([
      "Connecting",
      "Reading the question",
      "Writing the SQL",
      "Checking the SQL is safe",
      "Fixing the SQL",
      "Checking the SQL is safe",
      "Estimating the cost",
      "Choosing a chart",
    ]);
  });
});
