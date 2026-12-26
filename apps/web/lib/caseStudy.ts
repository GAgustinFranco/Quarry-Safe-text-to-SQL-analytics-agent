// Types and helpers for the /case-study page. The data file is generated from real eval reports by
// `uv run python -m quarry_api.evals.case_study` (apps/api); never edit its numbers by hand.

export type Metrics = {
  items: number;
  execution_accuracy: number;
  valid_sql_rate: number;
  repaired: number;
  repair_success_rate: number | null;
  blocked_rate: number;
  latency_ms_p50: number;
  latency_ms_p95: number;
  tokens_per_item: number;
  cost_usd: number;
};

export type Miss = { id: string; difficulty: string; category: string; note: string; status: string };

export type Run = {
  provider: string;
  model: string;
  generated_at: string;
  overall: Metrics;
  order_lenient_accuracy: number;
  by_difficulty: Record<string, Metrics>;
  failures: Record<string, number>;
  misses: Miss[];
};

export type AblationVariant = {
  variant: string;
  description: string;
  execution_accuracy: number;
  valid_sql_rate: number;
  schema_recall: number | null;
  input_tokens_per_item: number;
  output_tokens_per_item: number;
  latency_ms_p50: number;
};

export type CaseStudyData = {
  categories: Record<string, string>;
  runs: Run[];
  ablations: { model: string; items: number; variants: AblationVariant[] } | null;
};

export const DIFFICULTIES = ["easy", "medium", "hard"] as const;

export function pct(value: number | null | undefined): string {
  return value == null ? "—" : `${(value * 100).toFixed(1)}%`;
}

export function deltaPp(value: number, base: number): string {
  const pp = (value - base) * 100;
  return `${pp >= 0 ? "+" : ""}${pp.toFixed(1)} pp`;
}

export function deltaRel(value: number, base: number): string {
  if (base === 0) return "—";
  const rel = ((value - base) / base) * 100;
  return `${rel >= 0 ? "+" : ""}${rel.toFixed(1)}%`;
}

/** How many questions an accuracy stands for. */
export function rightCount(accuracy: number, items: number): number {
  return Math.round(accuracy * items);
}

export type Outcomes = { right: number; order: number; missed: number };

/** Splits the questions of one difficulty: right, right rows in an order nobody asked for, and the other misses. */
export function outcomes(run: Run, difficulty: string): Outcomes {
  const metrics = run.by_difficulty[difficulty];
  if (!metrics) return { right: 0, order: 0, missed: 0 };
  const right = rightCount(metrics.execution_accuracy, metrics.items);
  const order = run.misses.filter((m) => m.difficulty === difficulty && m.category === "unrequested_order").length;
  return { right, order, missed: metrics.items - right - order };
}

export type FailureRow = { category: string; label: string; counts: number[]; total: number };

/** One row per failure category with its miss count in each run, most frequent first. */
export function failureRows(data: CaseStudyData): FailureRow[] {
  const rows = Object.entries(data.categories).map(([category, label]) => {
    const counts = data.runs.map((run) => run.failures[category] ?? 0);
    return { category, label, counts, total: counts.reduce((a, b) => a + b, 0) };
  });
  return rows.filter((r) => r.total > 0).sort((a, b) => b.total - a.total || a.category.localeCompare(b.category));
}

/** Misses of one category across runs, tagged with the model, for the examples list. */
export function examplesOf(data: CaseStudyData, category: string, max = 3): (Miss & { model: string })[] {
  return data.runs
    .flatMap((run) => run.misses.filter((m) => m.category === category).map((m) => ({ ...m, model: run.model })))
    .slice(0, max);
}
