"""Ablations: the execution-accuracy harness run once per agent configuration, side by side.

Usage (from apps/api; same prerequisites as the harness):
``uv run python -m quarry_api.evals.ablations [--variant NAME]... [--dataset PATH]... [--ids FILE]
[--limit N] [--out DIR] [--oracle] [--resume]``

Each variant switches one component off (or on) against the production configuration:

- `baseline`: hybrid schema retrieval, up to `MAX_REPAIRS` repairs, zero-shot generation.
- `no_retrieval`: the whole catalog (every table, column and join) in every generation prompt.
- `no_repair`: `max_repairs = 0`, so the first rejected or failing SQL ends the run.
- `few_shot`: the generation prompt carries `prompts.DEMO_EXAMPLES` (demo-DB only).

All variants run the same items with the same LLM, validator and read-only executor. Besides the
harness metrics, each variant reports *schema recall*: the share of items whose generation prompt
held every table the gold SQL reads. Writes `<out>/<variant>/execution_accuracy.{json,md}` (one
harness report per variant, exportable to Assay as its own run) and `<out>/ablations.{json,md}`.
The side-by-side table is rebuilt from every variant report in `<out>` made by the same model on the
same items, so variants can run on different days (`--variant`, `--resume`, like the harness).
"""

import argparse
import asyncio
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp

from quarry_api.agent import prompts
from quarry_api.agent.graph import (
    MAX_REPAIRS,
    AgentDeps,
    AgentGraph,
    AgentState,
    build_graph,
    run_agent,
)
from quarry_api.catalog.retrieval import FullSchema
from quarry_api.config import Settings, get_settings
from quarry_api.evals.harness import (
    DEFAULT_DATASETS,
    DEFAULT_OUT,
    MAX_TRANSIENT_STREAK,
    Agent,
    EvalItem,
    GoldRunner,
    ItemResult,
    Metrics,
    build_report,
    eval_resources,
    load_items,
    load_results,
    oracle_llm,
    pending,
    run_eval,
    select_items,
    write_report,
)
from quarry_api.evals.harness import REPORT_NAME as HARNESS_REPORT
from quarry_api.providers.base import LLMProvider
from quarry_api.providers.factory import create_llm
from quarry_api.sql.executor import QueryResult
from quarry_api.sql.validator import validate_sql

REPORT_NAME = "ablations"


@dataclass(frozen=True)
class Variant:
    name: str
    description: str
    retrieval: bool = True
    max_repairs: int = MAX_REPAIRS
    few_shot: bool = False


VARIANTS = (
    Variant("baseline", f"hybrid retrieval, up to {MAX_REPAIRS} repairs, zero-shot"),
    Variant("no_retrieval", "full schema in every prompt", retrieval=False),
    Variant("no_repair", "first rejected or failing SQL ends the run", max_repairs=0),
    Variant(
        "few_shot", f"{len(prompts.DEMO_EXAMPLES)} demo-DB examples in the prompt", few_shot=True
    ),
)
VARIANTS_BY_NAME = {v.name: v for v in VARIANTS}


def gold_tables(sql: str) -> frozenset[str]:
    """Base tables a query reads (CTE names excluded)."""
    tree = sqlglot.parse_one(sql, read="postgres")
    ctes = {cte.alias_or_name for cte in tree.find_all(exp.CTE)}
    return frozenset(t.name for t in tree.find_all(exp.Table) if t.name not in ctes)


@dataclass(frozen=True)
class VariantSummary:
    variant: str
    description: str
    metrics: Metrics
    schema_recall: float | None  # None when no item reached schema retrieval
    schema_items: int  # items that reached schema retrieval (the recall denominator)
    input_tokens_per_item: float
    output_tokens_per_item: float


def schema_recall(
    items: Sequence[EvalItem], results: Sequence[ItemResult]
) -> tuple[float | None, int]:
    """Share of the items that reached schema retrieval whose prompt held every gold table."""
    sql = {item.id: item.sql for item in items}
    reached = [r for r in results if r.tables is not None and r.id in sql]
    hits = sum(gold_tables(sql[r.id]) <= set(r.tables or ()) for r in reached)
    return (hits / len(reached) if reached else None), len(reached)


async def run_variant(
    items: Sequence[EvalItem],
    agent: Agent,
    gold: GoldRunner,
    progress: Callable[[ItemResult], None] | None = None,
    previous: Sequence[ItemResult] = (),
) -> tuple[list[ItemResult], float | None, int]:
    """Evaluate one configuration; also return its schema recall and its denominator."""
    results = await run_eval(
        items, agent, gold, progress, previous, max_transient_streak=MAX_TRANSIENT_STREAK
    )
    recall, reached = schema_recall(items, results)
    return results, recall, reached


def summarize(
    variant: Variant, results: Sequence[ItemResult], recall: float | None, reached: int
) -> VariantSummary:
    metrics = build_report(results, {}).overall
    n = metrics.items or 1
    return VariantSummary(
        variant=variant.name,
        description=variant.description,
        metrics=metrics,
        schema_recall=recall,
        schema_items=reached,
        input_tokens_per_item=metrics.input_tokens / n,
        output_tokens_per_item=metrics.output_tokens / n,
    )


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def _delta_pp(value: float, base: float) -> str:
    return f"{(value - base) * 100:+.1f} pp"


def _delta_rel(value: float, base: float) -> str:
    return "—" if base == 0 else f"{(value - base) / base:+.1%}"


@dataclass(frozen=True)
class AblationReport:
    meta: dict[str, Any]
    variants: list[VariantSummary]

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    def to_markdown(self) -> str:
        meta = self.meta
        base = self.variants[0]
        lines = [
            "# Ablations",
            "",
            f"- Model: `{meta['provider']}` / `{meta['model']}` · embedder `{meta['embedder']}`",
            f"- Datasets: {', '.join(meta['datasets'])} ({meta['items']} items)",
            f"- Deltas are against `{base.variant}` · generated {meta['generated_at']}",
            *(
                [f"- **Incomplete: {meta['pending']} items pending**"]
                if meta.get("pending")
                else []
            ),
            "",
            "| Variant | Exec. accuracy | Δ acc. | Valid SQL | Repair success | Blocked "
            "| Schema recall | Input tok / item | Δ input tok | Output tok / item | Cost (USD) "
            "| Latency p50 (ms) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        bm = base.metrics
        for v in self.variants:
            m = v.metrics
            repair = "—" if m.repair_success_rate is None else f"{m.repair_success_rate:.1%}"
            lines.append(
                f"| `{v.variant}` | {m.execution_accuracy:.1%} "
                f"| {_delta_pp(m.execution_accuracy, bm.execution_accuracy)} "
                f"| {m.valid_sql_rate:.1%} | {repair} | {m.blocked_rate:.1%} "
                f"| {_pct(v.schema_recall)} | {v.input_tokens_per_item:.0f} "
                f"| {_delta_rel(v.input_tokens_per_item, base.input_tokens_per_item)} "
                f"| {v.output_tokens_per_item:.0f} | {m.cost_usd:.4f} | {m.latency_ms_p50:.0f} |"
            )
        lines += ["", "Variants:", ""]
        lines += [f"- `{v.variant}`: {v.description}." for v in self.variants]
        return "\n".join(lines) + "\n"


def write_ablations(report: AblationReport, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{REPORT_NAME}.json"
    md_path = out_dir / f"{REPORT_NAME}.md"
    json_path.write_text(json.dumps(report.to_json(), indent=2) + "\n", encoding="utf-8")
    md_path.write_text(report.to_markdown(), encoding="utf-8")
    return json_path, md_path


async def run(
    settings: Settings,
    datasets: Sequence[Path],
    variants: Sequence[Variant],
    out_dir: Path,
    *,
    limit: int | None,
    oracle: bool,
    ids: Path | None = None,
    resume: bool = False,
) -> AblationReport:
    items = select_items(load_items(datasets), ids, limit)

    async with eval_resources(settings) as res:
        source, executor = res.source, res.executor
        max_rows = executor.limits.max_rows + 1
        full_schema = FullSchema(res.retriever.catalog)

        async def gold(sql: str) -> QueryResult:
            verdict = validate_sql(sql, allowed_tables=source.allowed_tables, max_rows=max_rows)
            if not verdict.ok:
                raise ValueError(f"gold SQL rejected by the validator: {verdict.reason}")
            return await executor.execute_async(verdict)

        llm: LLMProvider = oracle_llm(items) if oracle else create_llm(settings, res.client)
        model = f"{llm.model} (oracle)" if oracle else llm.model
        common = {
            "provider": llm.name,
            "model": model,
            "embedder": res.embedder.model,
            "datasets": [path.name for path in datasets],
            "ids": ids.name if ids else None,
            "items": len(items),
        }
        for variant in variants:
            print(f"== {variant.name}", file=sys.stderr)
            deps = AgentDeps(
                llm=llm,
                retriever=res.retriever if variant.retrieval else full_schema,
                executor=executor,
                allowed_tables=source.allowed_tables,
                max_repairs=variant.max_repairs,
                examples=prompts.DEMO_EXAMPLES if variant.few_shot else (),
            )
            graph = build_graph(deps)

            async def agent(question: str, graph: AgentGraph = graph) -> AgentState:
                return await run_agent(graph, question)

            def progress(r: ItemResult) -> None:
                mark = "ok  " if r.correct else "MISS"
                print(f"{mark} {r.id} {r.status} {r.latency_ms:.0f}ms", file=sys.stderr)

            meta = {**common, "variant": variant.name, "max_repairs": variant.max_repairs}
            path = out_dir / variant.name / f"{HARNESS_REPORT}.json"
            previous = load_results(path, meta) if resume else []
            results, _, _ = await run_variant(items, agent, gold, progress, previous)
            meta["pending"] = pending(items, results)
            meta["generated_at"] = datetime.now(UTC).isoformat(timespec="seconds")
            write_report(build_report(results, meta), out_dir / variant.name)

    return collect(items, out_dir, common)


def collect(items: Sequence[EvalItem], out_dir: Path, common: dict[str, Any]) -> AblationReport:
    """Side-by-side table of every variant report in `out_dir` from this model and these items."""
    summaries: list[VariantSummary] = []
    pending_items = 0
    for variant in VARIANTS:
        path = out_dir / variant.name / f"{HARNESS_REPORT}.json"
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if any(data["meta"].get(k) != common[k] for k in ("provider", "model", "ids", "items")):
            continue  # another model or item set: not comparable
        results = [ItemResult(**raw) for raw in data["items"]]
        recall, reached = schema_recall(items, results)
        summaries.append(summarize(variant, results, recall, reached))
        pending_items += data["meta"].get("pending", 0)
    meta = {
        **common,
        "pending": pending_items,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    return AblationReport(meta, summaries)


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Ablations of the text-to-SQL agent.")
    parser.add_argument(
        "--variant",
        action="append",
        choices=list(VARIANTS_BY_NAME),
        help="variant to run (repeatable; default: all, baseline first)",
    )
    parser.add_argument("--dataset", type=Path, action="append", help="dataset JSON (repeatable)")
    parser.add_argument("--ids", type=Path, help="JSON list of item ids to evaluate (a subset)")
    parser.add_argument("--limit", type=int, help="evaluate only the first N items")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT / "ablations", help="report dir")
    parser.add_argument("--oracle", action="store_true", help="fake LLM that returns the gold SQL")
    parser.add_argument(
        "--resume", action="store_true", help="keep finished items of each variant's report"
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    args = parse_args(argv)
    names = args.variant or list(VARIANTS_BY_NAME)
    if "baseline" in names:  # deltas are against the first variant
        names = ["baseline", *[n for n in names if n != "baseline"]]
    variants = [VARIANTS_BY_NAME[n] for n in dict.fromkeys(names)]
    datasets = args.dataset or list(DEFAULT_DATASETS)
    report = asyncio.run(
        run(
            get_settings(),
            datasets,
            variants,
            args.out,
            limit=args.limit,
            oracle=args.oracle,
            ids=args.ids,
            resume=args.resume,
        )
    )
    json_path, md_path = write_ablations(report, args.out)
    for v in report.variants:
        print(
            f"{v.variant:<13} accuracy {v.metrics.execution_accuracy:.1%} "
            f"schema recall {_pct(v.schema_recall)} input tok/item {v.input_tokens_per_item:.0f}"
        )
    print(f"wrote {json_path} and {md_path}")
    if report.meta["pending"]:
        print(f"{report.meta['pending']} items pending (provider quota?): re-run with --resume")


if __name__ == "__main__":
    main()
