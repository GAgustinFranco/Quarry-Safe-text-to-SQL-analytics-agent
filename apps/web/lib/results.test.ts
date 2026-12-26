import { describe, expect, it } from "vitest";

import type { AgentEvent } from "./api/events";
import {
  type ChartSpec,
  buildChart,
  histogram,
  isNumericColumn,
  lastDone,
  maxSeq,
  pendingApproval,
  rerunQuestion,
  rerunSql,
  runError,
  shiftSeq,
  toCsv,
  toNumber,
} from "./results";

const spec = (s: Partial<ChartSpec> & Pick<ChartSpec, "type">): ChartSpec => ({ source: "rules", ...s });

const paused: AgentEvent[] = [
  { type: "run_started", seq: 1, run_id: "r" },
  { type: "approval_required", seq: 2, run_id: "r", sql: "SELECT 1", cost: 900, threshold: 500 },
  { type: "done", seq: 3, run_id: "r", status: "awaiting_approval" },
] as AgentEvent[];

describe("run state helpers", () => {
  it("finds the pending approval and clears it once a later done arrives", () => {
    expect(pendingApproval(paused)?.sql).toBe("SELECT 1");
    const resumed = [...paused, shiftSeq({ type: "done", seq: 2, run_id: "r", status: "answered" } as AgentEvent, maxSeq(paused))];
    expect(resumed.at(-1)?.seq).toBe(5);
    expect(lastDone(resumed)?.status).toBe("answered");
    expect(pendingApproval(resumed)).toBeUndefined();
  });

  it("returns the run error of a run without done", () => {
    const events = [{ type: "error", seq: 2, code: "internal_error", message: "boom" }] as AgentEvent[];
    expect(runError(events)?.message).toBe("boom");
    expect(lastDone(events)).toBeUndefined();
  });
});

describe("cells", () => {
  it("parses numbers and decimal strings only", () => {
    expect(toNumber(3)).toBe(3);
    expect(toNumber("12.50")).toBe(12.5);
    expect(toNumber("2024-01-01")).toBeNull();
    expect(toNumber("")).toBeNull();
    expect(toNumber(null)).toBeNull();
    expect(isNumericColumn([["1"], [null], ["2.5"]], 0)).toBe(true);
    expect(isNumericColumn([[null]], 0)).toBe(false);
  });
});

describe("toCsv", () => {
  it("quotes, renders null as empty and guards formulas but not negative numbers", () => {
    const csv = toCsv(["name", "note", "delta"], [
      ["Acme, Inc", 'say "hi"', "-5"],
      ["=HYPERLINK(\"x\")", null, -1.5],
      ["@cmd", "line\nbreak", 0],
    ]);
    expect(csv.split("\r\n")).toEqual([
      "name,note,delta",
      '"Acme, Inc","say ""hi""",-5',
      `"'=HYPERLINK(""x"")",,-1.5`,
      `'@cmd,"line\nbreak",0`,
      "",
    ]);
  });
});

describe("buildChart", () => {
  const columns = ["month", "region", "revenue", "orders"];
  const rows = [
    ["2024-01-01", "EU", "100.50", 3],
    ["2024-01-01", "US", "80", 2],
    ["2024-02-01", "EU", "120", 4],
  ];

  it("returns null for table specs, empty results and unknown columns", () => {
    expect(buildChart(spec({ type: "table" }), columns, rows)).toBeNull();
    expect(buildChart(spec({ type: "bar", x: "month", y: ["revenue"] }), columns, [])).toBeNull();
    expect(buildChart(spec({ type: "bar", x: "month", y: ["nope"] }), columns, rows)).toBeNull();
    expect(buildChart(null, columns, rows)).toBeNull();
  });

  it("builds bar data with numeric keys per y column", () => {
    const model = buildChart(spec({ type: "bar", x: "region", y: ["revenue", "orders"] }), columns, rows);
    expect(model).toEqual({
      kind: "bar",
      x: "region",
      keys: ["revenue", "orders"],
      data: [
        { region: "EU", revenue: 100.5, orders: 3 },
        { region: "US", revenue: 80, orders: 2 },
        { region: "EU", revenue: 120, orders: 4 },
      ],
    });
  });

  it("pivots a series column into one key per series", () => {
    const model = buildChart(spec({ type: "line", x: "month", y: ["revenue"], series: "region" }), columns, rows);
    expect(model).toEqual({
      kind: "line",
      x: "month",
      keys: ["EU", "US"],
      data: [
        { month: "2024-01-01", EU: 100.5, US: 80 },
        { month: "2024-02-01", EU: 120 },
      ],
    });
  });

  it("falls back to the table past eight series", () => {
    const many = Array.from({ length: 9 }, (_, i) => ["2024-01-01", `r${i}`, "1", 1]);
    expect(buildChart(spec({ type: "bar", x: "month", y: ["revenue"], series: "region" }), columns, many)).toBeNull();
  });

  it("builds single value, scatter and histogram models", () => {
    expect(buildChart(spec({ type: "single_value", y: ["total"] }), ["total"], [["6893300.79"]])).toEqual({
      kind: "single_value",
      label: "total",
      value: "6,893,300.79",
    });
    const scatter = buildChart(spec({ type: "scatter", x: "orders", y: ["revenue"] }), columns, rows);
    expect(scatter).toMatchObject({ kind: "scatter", x: "orders", y: "revenue" });
    expect(scatter && "data" in scatter && scatter.data).toHaveLength(3);
    const hist = buildChart(spec({ type: "histogram", x: "orders" }), columns, rows);
    expect(hist?.kind).toBe("histogram");
  });
});

describe("histogram", () => {
  it("bins values into equal-width ranges that count every value", () => {
    const bins = histogram([1, 2, 2, 3, 4, 10]);
    expect(bins.reduce((n, b) => n + (b.count as number), 0)).toBe(6);
    expect(bins[0].bin).toBe("1–3.25");
    expect(histogram([5, 5])).toEqual([{ bin: "5", count: 2 }]);
  });
});

describe("rerunQuestion", () => {
  it("wraps edited SQL as a follow-up question", () => {
    expect(rerunQuestion("  SELECT 1 \n")).toBe("Run exactly this SQL query and summarize the result:\nSELECT 1");
  });

  it("gives the SQL back, and nothing for a normal question", () => {
    expect(rerunSql(rerunQuestion("SELECT 1"))).toBe("SELECT 1");
    expect(rerunSql("How many orders?")).toBeUndefined();
  });
});
