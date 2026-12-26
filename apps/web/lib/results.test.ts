import { describe, expect, it } from "vitest";

import type { AgentEvent } from "./api/events";
import {
  type ChartSpec,
  buildChart,
  columnFormatter,
  groupDigits,
  histogram,
  isNumericColumn,
  lastDone,
  maxSeq,
  pendingApproval,
  rerunQuestion,
  rerunSql,
  runError,
  shiftSeq,
  shortNumber,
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

  it("builds bar data with one value per y column", () => {
    const model = buildChart(spec({ type: "bar", x: "region", y: ["revenue", "orders"] }), columns, rows);
    expect(model).toEqual({
      kind: "bar",
      x: "region",
      title: null,
      names: ["revenue", "orders"],
      panels: [[0], [1]], // 120 against 4: one axis would flatten the orders
      horizontal: false,
      data: [
        { x: "EU", v: [100.5, 3] },
        { x: "US", v: [80, 2] },
        { x: "EU", v: [120, 4] },
      ],
    });
  });

  it("pivots a series column into one name per series, with gaps as null", () => {
    const model = buildChart(spec({ type: "line", x: "month", y: ["revenue"], series: "region" }), columns, rows);
    expect(model).toMatchObject({
      kind: "line",
      title: "revenue by region",
      names: ["EU", "US"],
      panels: [[0, 1]],
      data: [
        { x: "Jan 2024", v: [100.5, 80] },
        { x: "Feb 2024", v: [120, null] },
      ],
    });
  });

  it("keeps hostile series names apart from the x value", () => {
    const hostile = [["a", "month", 1], ["a", "__proto__", 2], ["a", "x.y", 3]];
    const model = buildChart(spec({ type: "bar", x: "month", y: ["n"], series: "s" }), ["month", "s", "n"], hostile);
    expect(model).toMatchObject({ names: ["month", "__proto__", "x.y"], data: [{ x: "a", v: [1, 2, 3] }] });
  });

  it("lays bars out by label: categories across, dates up", () => {
    const bar = (values: string[]) =>
      buildChart(spec({ type: "bar", x: "k", y: ["n"] }), ["k", "n"], values.map((v, i) => [v, i + 1]));
    expect(bar(["EU", "US"])).toMatchObject({ horizontal: true });
    expect(bar(["2024-01-01", "2024-01-08"])).toMatchObject({ horizontal: false, data: [{ x: "Jan 1, 2024" }, { x: "Jan 8, 2024" }] });
  });

  it("falls back to the table past eight series, too many bars or no values at all", () => {
    const many = Array.from({ length: 9 }, (_, i) => ["2024-01-01", `r${i}`, "1", 1]);
    expect(buildChart(spec({ type: "bar", x: "month", y: ["revenue"], series: "region" }), columns, many)).toBeNull();
    const bars = (x: (i: number) => string) => Array.from({ length: 61 }, (_, i) => [x(i), 1]);
    const bar = spec({ type: "bar", x: "k", y: ["n"] });
    expect(buildChart(bar, ["k", "n"], bars((i) => `item ${i}`))).toBeNull();
    expect(buildChart(bar, ["k", "n"], bars((i) => `${1950 + i}-01-01`))).toMatchObject({ kind: "line" });
    expect(buildChart(bar, ["k", "n"], [["a", null], ["b", null]])).toBeNull();
  });

  it("builds single value, scatter and histogram models", () => {
    expect(buildChart(spec({ type: "single_value", y: ["total"] }), ["category", "total"], [["Garden", "6893300.79"]])).toEqual({
      kind: "single_value",
      label: "total",
      value: "6,893,300.79",
      context: [{ label: "category", value: "Garden" }],
    });
    expect(buildChart(spec({ type: "single_value", y: ["total"] }), ["total"], [[null]])).toMatchObject({ value: "No value" });
    expect(buildChart(spec({ type: "single_value", y: ["orders"] }), ["orders"], [[8732]])).toMatchObject({ value: "8,732" });
    const scatter = buildChart(spec({ type: "scatter", x: "orders", y: ["revenue"] }), columns, [...rows, [null, null, null, 1]]);
    expect(scatter).toMatchObject({ kind: "scatter", x: "orders", y: "revenue" });
    expect(scatter && "data" in scatter && scatter.data).toHaveLength(3);
    const hist = buildChart(spec({ type: "histogram", x: "orders" }), columns, rows);
    expect(hist?.kind).toBe("histogram");
  });
});

describe("number and date formats", () => {
  const format = (name: string, values: unknown[]) => {
    const rows = values.map((v) => [v]);
    return values.map(columnFormatter(name, rows, 0));
  };

  it("groups digits without losing any", () => {
    expect(groupDigits("-12345678901234567890.10")).toBe("-12,345,678,901,234,567,890.10");
    expect(groupDigits("1e+30")).toBe("1e+30");
  });

  it("groups amounts but not identifiers, years, codes or small integers", () => {
    expect(format("revenue", ["48211.40", 900, null])).toEqual(["48,211.40", "900", "NULL"]);
    expect(format("customer_id", [1234567])).toEqual(["1234567"]);
    expect(format("paid", [48211])).toEqual(["48,211"]);
    expect(format("y", [2024, 2025])).toEqual(["2024", "2025"]);
    expect(format("store", ["00123", "45678"])).toEqual(["00123", "45678"]);
  });

  it("shortens long decimals for display", () => {
    expect(format("avg", ["1234.5678901234567890", "0.00001234567", "0E-20"])).toEqual(["1,234.5679", "0.00001235", "0"]);
  });

  it("drops the time only when every value is at midnight", () => {
    expect(format("d", ["2024-01-01T00:00:00", null])).toEqual(["2024-01-01", "NULL"]);
    expect(format("d", ["2024-01-01T00:00:00", "2024-01-01T09:30:00"])).toEqual(["2024-01-01 00:00:00", "2024-01-01 09:30:00"]);
  });

  it("shortens axis numbers", () => {
    expect([shortNumber(48211.4, true), shortNumber(1234.5), shortNumber(0.000123), shortNumber(1e20)]).toEqual([
      "48.21K",
      "1,234.5",
      "0.000123",
      "1.00e+20",
    ]);
  });
});

describe("histogram", () => {
  it("bins values into equal-width ranges that count every value", () => {
    const bins = histogram([1, 2, 2, 3, 4, 10]);
    expect(bins.reduce((n, b) => n + (b.v[0] ?? 0), 0)).toBe(6);
    expect(bins[0].x).toBe("1 to 3.25");
    expect(histogram([5, 5])).toEqual([{ x: "5", v: [2] }]);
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
