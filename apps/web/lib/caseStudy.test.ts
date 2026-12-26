import { describe, expect, it } from "vitest";

import { type CaseStudyData, DIFFICULTIES, type Run, deltaPp, deltaRel, examplesOf, failureRows, outcomes, pct } from "./caseStudy";
import raw from "./caseStudyData.json";

const metrics = {
  items: 10, execution_accuracy: 0.7, valid_sql_rate: 0.9, repaired: 1, repair_success_rate: 1,
  blocked_rate: 0, latency_ms_p50: 1, latency_ms_p95: 2, tokens_per_item: 100, cost_usd: 0,
};

const run = (model: string, failures: Record<string, number>, misses: Run["misses"] = []): Run => ({
  provider: "p", model, generated_at: "t", overall: metrics, order_lenient_accuracy: 0.8,
  by_difficulty: { easy: metrics }, failures, misses,
});

const data: CaseStudyData = {
  categories: { wrong_join: "Wrong join", date_logic: "Date logic", aggregation: "Aggregation" },
  runs: [
    run("a", { wrong_join: 1, date_logic: 2 }, [
      { id: "q1", difficulty: "easy", category: "date_logic", note: "n1", status: "answered" },
      { id: "q2", difficulty: "hard", category: "date_logic", note: "n2", status: "answered" },
    ]),
    run("b", { wrong_join: 3 }, [
      { id: "q3", difficulty: "easy", category: "date_logic", note: "n3", status: "answered" },
    ]),
  ],
  ablations: null,
};

describe("case study helpers", () => {
  it("formats percentages and deltas", () => {
    expect(pct(0.717)).toBe("71.7%");
    expect(pct(null)).toBe("—");
    expect(deltaPp(0.65, 0.7)).toBe("-5.0 pp");
    expect(deltaRel(120, 100)).toBe("+20.0%");
    expect(deltaRel(1, 0)).toBe("—");
  });

  it("lists failure categories with counts per run, most frequent first, empty ones dropped", () => {
    expect(failureRows(data)).toEqual([
      { category: "wrong_join", label: "Wrong join", counts: [1, 3], total: 4 },
      { category: "date_logic", label: "Date logic", counts: [2, 0], total: 2 },
    ]);
  });

  it("collects examples of a category across runs with their model", () => {
    const examples = examplesOf(data, "date_logic", 2);
    expect(examples.map((e) => [e.model, e.id])).toEqual([["a", "q1"], ["a", "q2"]]);
  });

  it("splits a difficulty into right, unrequested order and missed", () => {
    const misses = ["unrequested_order", "date_logic", "date_logic"].map((category, i) => ({
      id: `q${i}`, difficulty: "easy", category, note: "", status: "answered",
    }));
    expect(outcomes(run("a", {}, misses), "easy")).toEqual({ right: 7, order: 1, missed: 2 });
    expect(outcomes(run("a", {}), "hard")).toEqual({ right: 0, order: 0, missed: 0 });
  });

  it("draws the real data without losing a question", () => {
    for (const r of (raw as CaseStudyData).runs) {
      const parts = DIFFICULTIES.map((d) => outcomes(r, d));
      const sum = (key: "right" | "order" | "missed") => parts.reduce((n, p) => n + p[key], 0);
      expect(sum("right") / r.overall.items).toBeCloseTo(r.overall.execution_accuracy);
      expect((sum("right") + sum("order")) / r.overall.items).toBeCloseTo(r.order_lenient_accuracy);
      expect(sum("order") + sum("missed")).toBe(r.misses.length);
    }
  });
});
