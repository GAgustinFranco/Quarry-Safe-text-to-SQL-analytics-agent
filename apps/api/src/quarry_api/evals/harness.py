"""Execution-accuracy harness: run the agent on the text-to-SQL gold sets and score the results.

Usage (from apps/api; analytics DB seeded, app DB catalog refreshed for the configured embedder):
``uv run python -m quarry_api.evals.harness [--dataset PATH]... [--ids FILE] [--limit N] [--out DIR]
[--oracle] [--resume]``

Model-agnostic: the LLM comes from settings (`LLM_PROVIDER`, `LLM_MODEL`, ...) like the API's, and
the report records which one ran. Each item's gold SQL and the agent's SQL run through the same
validator and read-only executor; `compare.compare_results` decides the execution match. BIRD-style
items append their `evidence` to the question. The EXPLAIN approval gate is off (no human in the
loop) and items run one at a time (free-tier rate limits). `--oracle` swaps the LLM for a fake that
answers with the gold SQL: a sanity check of the harness itself (expect 100%), not a model result.

Writes `execution_accuracy.json` (metrics + every item) and `execution_accuracy.md` to `--out`.

Free tiers have daily quotas, so a run may span days: after `MAX_TRANSIENT_STREAK` consecutive
transient provider failures (HTTP 408/429/5xx, transport errors) the run stops and the report lists
the rest as pending; `--resume` keeps the finished items of the report in `--out` (same model only)
and runs the pending and transient-failed ones again. Model mistakes are never re-run.
"""

import argparse
import asyncio
import json
import math
import re
import sys
import time
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker

from quarry_api.agent import prompts
from quarry_api.agent.graph import (
    MAX_REPAIRS,
    AgentDeps,
    AgentState,
    AgentStatus,
    build_graph,
    run_agent,
)
from quarry_api.analytics.datasource import (
    DataSourceInfo,
    ensure_read_only,
    inspect_datasource_async,
)
from quarry_api.catalog.retrieval import SchemaRetriever, load_catalog
from quarry_api.config import Settings, get_settings
from quarry_api.db import create_engine
from quarry_api.evals.compare import compare_results
from quarry_api.providers.base import LLMProvider, Message
from quarry_api.providers.embeddings import Embedder
from quarry_api.providers.factory import create_embedder, create_http_client, create_llm
from quarry_api.providers.fake import FakeLLM
from quarry_api.sql.executor import QueryResult, SafeExecutor
from quarry_api.sql.validator import validate_sql

EVALS_DIR = Path(__file__).resolve().parents[3] / "evals"
DEFAULT_DATASETS = (EVALS_DIR / "text_to_sql_gold.json", EVALS_DIR / "text_to_sql_adapted.json")
DEFAULT_OUT = EVALS_DIR / "reports"
DIFFICULTIES = ("easy", "medium", "hard")
REPORT_NAME = "execution_accuracy"
_MAX_REASON_CHARS = 200
MAX_TRANSIENT_STREAK = 3
_TRANSIENT = re.compile(r"^(HTTP (408|429|5\d\d) after|request failed: )")

Agent = Callable[[str], Awaitable[AgentState]]
GoldRunner = Callable[[str], Awaitable[QueryResult]]


@dataclass(frozen=True)
class EvalItem:
    id: str
    dataset: str
    difficulty: str
    category: str
    order_matters: bool
    question: str
    sql: str
    evidence: str | None = None

    @property
    def prompt(self) -> str:
        """What the agent is asked: the question, plus the BIRD-style evidence when present."""
        return f"{self.question}\nEvidence: {self.evidence}" if self.evidence else self.question


@dataclass(frozen=True)
class ItemResult:
    id: str
    dataset: str
    difficulty: str
    category: str
    status: str  # AgentStatus value
    correct: bool  # execution match with the gold result
    valid_sql: bool  # final SQL passed the validator and executed without a DB error
    repairs: int
    latency_ms: float
    input_tokens: int
    output_tokens: int
    cost_usd: float
    sql: str | None
    reason: str | None  # mismatch reason, error or clarification (None when correct)
    tables: list[str] | None = None  # tables in the generation prompt (None: never retrieved)

    @property
    def transient(self) -> bool:
        """Failed on a rate limit or outage, not on the model's output: worth running again."""
        return self.status == AgentStatus.ERROR and bool(_TRANSIENT.match(self.reason or ""))


@dataclass(frozen=True)
class Metrics:
    items: int
    execution_accuracy: float
    valid_sql_rate: float
    repaired: int  # items that needed at least one repair
    repair_success_rate: float | None  # of those, share that ended with valid SQL; None if none
    blocked_rate: float
    statuses: dict[str, int]
    latency_ms_mean: float
    latency_ms_p50: float
    latency_ms_p95: float
    input_tokens: int
    output_tokens: int
    tokens_per_item: float
    cost_usd: float


@dataclass(frozen=True)
class Report:
    meta: dict[str, Any]
    overall: Metrics
    by_difficulty: dict[str, Metrics]
    items: list[ItemResult]

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    def to_markdown(self) -> str:
        meta = self.meta
        lines = [
            "# Execution accuracy",
            "",
            f"- Model: `{meta['provider']}` / `{meta['model']}`",
            f"- Datasets: {', '.join(meta['datasets'])} ({meta['items']} items)",
            f"- Max repairs: {meta['max_repairs']} · generated {meta['generated_at']}",
            *(
                [f"- **Incomplete: {meta['pending']} items pending**"]
                if meta.get("pending")
                else []
            ),
            "",
            "| Difficulty | Items | Exec. accuracy | Valid SQL | Repair success | Blocked "
            "| Latency p50 / p95 (ms) | Tokens / item | Cost (USD) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        rows = [(name, m) for name, m in self.by_difficulty.items()] + [("**all**", self.overall)]
        for name, m in rows:
            repair = (
                "—"
                if m.repair_success_rate is None
                else f"{m.repair_success_rate:.1%} ({m.repaired})"
            )
            lines.append(
                f"| {name} | {m.items} | {m.execution_accuracy:.1%} | {m.valid_sql_rate:.1%} "
                f"| {repair} | {m.blocked_rate:.1%} | {m.latency_ms_p50:.0f} / "
                f"{m.latency_ms_p95:.0f} | {m.tokens_per_item:.0f} | {m.cost_usd:.4f} |"
            )
        statuses = ", ".join(f"{k}: {v}" for k, v in sorted(self.overall.statuses.items()))
        lines += ["", f"Outcomes: {statuses}.", ""]
        misses = [r for r in self.items if not r.correct]
        lines += [f"## Misses ({len(misses)})", ""]
        if misses:
            lines += ["| Item | Difficulty | Category | Status | Reason |", "|---|---|---|---|---|"]
            for r in misses:
                reason = (r.reason or "").replace("|", "\\|").replace("\n", " ")
                lines.append(f"| {r.id} | {r.difficulty} | {r.category} | {r.status} | {reason} |")
        else:
            lines.append("None.")
        return "\n".join(lines) + "\n"


def load_items(paths: Sequence[Path]) -> list[EvalItem]:
    items: list[EvalItem] = []
    for path in paths:
        for raw in json.loads(path.read_text(encoding="utf-8")):
            items.append(
                EvalItem(
                    id=raw["id"],
                    dataset=path.name,
                    difficulty=raw["difficulty"],
                    category=raw["category"],
                    order_matters=raw["order_matters"],
                    question=raw["question"],
                    sql=raw["sql"],
                    evidence=raw.get("evidence"),
                )
            )
    return items


def select_items(
    items: Sequence[EvalItem], ids_path: Path | None, limit: int | None
) -> list[EvalItem]:
    """Keep the items listed in the JSON id list at `ids_path` (dataset order), then `limit`."""
    if ids_path is not None:
        wanted = set(json.loads(ids_path.read_text(encoding="utf-8")))
        missing = wanted - {item.id for item in items}
        if missing:
            raise ValueError(f"ids not in the datasets: {sorted(missing)}")
        items = [item for item in items if item.id in wanted]
    return list(items)[:limit]


def load_results(path: Path, meta: dict[str, Any]) -> list[ItemResult]:
    """Items of an earlier report at `path` to resume from; empty if there is none.

    Refuses a report of another provider or model: resuming must not mix models in one run.
    """
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    for key in ("provider", "model"):
        if data["meta"].get(key) != meta[key]:
            found = data["meta"].get(key)
            raise ValueError(f"{path} was made by {key} {found!r}, not {meta[key]!r}")
    return [ItemResult(**raw) for raw in data["items"]]


def _short(text: str | None) -> str | None:
    return None if text is None else text[:_MAX_REASON_CHARS]


async def evaluate_item(item: EvalItem, agent: Agent, gold: GoldRunner) -> ItemResult:
    """Run the agent on one item and score it; agent crashes count as errors, not as aborts."""
    expected = await gold(item.sql)  # a broken gold query is a dataset bug: let it raise
    started = time.perf_counter()
    try:
        state = await agent(item.prompt)
    except Exception as exc:
        state = {"status": AgentStatus.ERROR, "error": f"{type(exc).__name__}: {exc}"}
    latency_ms = round((time.perf_counter() - started) * 1000, 1)

    status = state.get("status")
    result = state.get("result")
    valid = status == AgentStatus.ANSWERED and result is not None
    if valid and result is not None:
        match = compare_results(
            result.rows,
            result.columns,
            expected.rows,
            expected.columns,
            order_matters=item.order_matters,
            truncated=result.truncated is not None,
        )
        correct, reason = match.ok, match.reason
    else:
        correct = False
        reason = state.get("error") or state.get("clarification") or "no result"
    verdict = state.get("verdict")
    sql = verdict.sql if verdict is not None and verdict.ok else state.get("sql")
    usages = state.get("usages", [])
    return ItemResult(
        id=item.id,
        dataset=item.dataset,
        difficulty=item.difficulty,
        category=item.category,
        status=str(status.value) if status is not None else "unknown",
        correct=correct,
        valid_sql=valid,
        repairs=state.get("repairs", 0),
        latency_ms=latency_ms,
        input_tokens=sum(u.input_tokens for u in usages),
        output_tokens=sum(u.output_tokens for u in usages),
        cost_usd=sum(u.cost_usd for u in usages),
        sql=sql,
        reason=_short(reason),
        tables=sorted(state["tables"]) if "tables" in state else None,
    )


async def run_eval(
    items: Sequence[EvalItem],
    agent: Agent,
    gold: GoldRunner,
    progress: Callable[[ItemResult], None] | None = None,
    previous: Sequence[ItemResult] = (),
    max_transient_streak: int | None = None,
) -> list[ItemResult]:
    """Evaluate the items in order, reusing finished `previous` results (resume).

    After `max_transient_streak` consecutive transient failures (quota exhausted) the remaining
    items are skipped: they are missing from the results, i.e. pending.
    """
    done = {r.id: r for r in previous if not r.transient}
    results = []
    streak = 0
    for item in items:
        if item.id in done:
            results.append(done[item.id])
            continue
        if max_transient_streak is not None and streak >= max_transient_streak:
            continue
        result = await evaluate_item(item, agent, gold)
        streak = streak + 1 if result.transient else 0
        if progress:
            progress(result)
        results.append(result)
    return results


def pending(items: Sequence[EvalItem], results: Sequence[ItemResult]) -> int:
    """Items still to run: skipped or failed transiently. A publishable report has 0."""
    finished = {r.id for r in results if not r.transient}
    return sum(item.id not in finished for item in items)


def _percentile(sorted_values: Sequence[float], q: float) -> float:
    """Nearest-rank percentile (0 for no values)."""
    if not sorted_values:
        return 0.0
    rank = max(1, math.ceil(q * len(sorted_values)))
    return sorted_values[rank - 1]


def compute_metrics(results: Sequence[ItemResult]) -> Metrics:
    n = len(results)
    repaired = [r for r in results if r.repairs > 0]
    latencies = sorted(r.latency_ms for r in results)
    input_tokens = sum(r.input_tokens for r in results)
    output_tokens = sum(r.output_tokens for r in results)

    def rate(count: int) -> float:
        return count / n if n else 0.0

    return Metrics(
        items=n,
        execution_accuracy=rate(sum(r.correct for r in results)),
        valid_sql_rate=rate(sum(r.valid_sql for r in results)),
        repaired=len(repaired),
        repair_success_rate=(
            sum(r.valid_sql for r in repaired) / len(repaired) if repaired else None
        ),
        blocked_rate=rate(sum(r.status == AgentStatus.BLOCKED for r in results)),
        statuses=dict(Counter(r.status for r in results)),
        latency_ms_mean=round(sum(latencies) / n, 1) if n else 0.0,
        latency_ms_p50=_percentile(latencies, 0.5),
        latency_ms_p95=_percentile(latencies, 0.95),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        tokens_per_item=(input_tokens + output_tokens) / n if n else 0.0,
        cost_usd=sum(r.cost_usd for r in results),
    )


def build_report(results: Sequence[ItemResult], meta: dict[str, Any]) -> Report:
    by_difficulty = {
        d: compute_metrics([r for r in results if r.difficulty == d])
        for d in DIFFICULTIES
        if any(r.difficulty == d for r in results)
    }
    return Report(meta, compute_metrics(results), by_difficulty, list(results))


def write_report(report: Report, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{REPORT_NAME}.json"
    md_path = out_dir / f"{REPORT_NAME}.md"
    json_path.write_text(json.dumps(report.to_json(), indent=2) + "\n", encoding="utf-8")
    md_path.write_text(report.to_markdown(), encoding="utf-8")
    return json_path, md_path


_QUESTION = re.compile(r"<question>\n(.*?)\n</question>", re.DOTALL)


def oracle_llm(items: Sequence[EvalItem]) -> FakeLLM:
    """A fake LLM that answers each item with its gold SQL (harness sanity check, no network)."""
    answers = {item.prompt: item.sql for item in items}

    def respond(messages: list[Message]) -> str:
        system = "\n".join(m.content for m in messages if m.role == "system")
        found = _QUESTION.search("\n".join(m.content for m in messages if m.role == "user"))
        question = found.group(1) if found else ""
        if prompts.UNDERSTAND_SYSTEM in system:
            return json.dumps({"answerable": True, "question": question})
        if prompts.GENERATE_SYSTEM in system or prompts.REPAIR_SYSTEM in system:
            return json.dumps({"sql": answers.get(question, "SELECT 1")})
        return "oracle"  # summaries; chart choices fall back to the rule-based default

    return FakeLLM(respond)


@dataclass(frozen=True)
class EvalResources:
    """What every eval builds the agent from, the same way the API does."""

    source: DataSourceInfo
    executor: SafeExecutor
    client: httpx.AsyncClient
    embedder: Embedder
    retriever: SchemaRetriever


@asynccontextmanager
async def eval_resources(settings: Settings) -> AsyncIterator[EvalResources]:
    """Read-only-checked data source, executor, HTTP client and schema retriever."""
    source = await inspect_datasource_async(settings)
    ensure_read_only(source)
    executor = SafeExecutor.from_settings(settings)
    engine = create_engine(settings)
    try:
        async with create_http_client(settings) as client:
            embedder = create_embedder(settings, client)
            async with async_sessionmaker(engine)() as session:
                catalog = await load_catalog(session, embedder.model)
            retriever = SchemaRetriever(catalog, embedder)
            yield EvalResources(source, executor, client, embedder, retriever)
    finally:
        await engine.dispose()


async def run(
    settings: Settings,
    datasets: Sequence[Path],
    *,
    limit: int | None,
    oracle: bool,
    ids: Path | None = None,
    resume_from: Path | None = None,
) -> Report:
    """Build the agent like the API does (minus the approval gate) and evaluate it."""
    items = select_items(load_items(datasets), ids, limit)

    def progress(r: ItemResult) -> None:
        mark = "ok  " if r.correct else "MISS"
        print(f"{mark} {r.id} [{r.difficulty}] {r.status} {r.latency_ms:.0f}ms", file=sys.stderr)

    async with eval_resources(settings) as res:
        source, executor = res.source, res.executor
        max_rows = executor.limits.max_rows + 1  # same LIMIT injection as the agent's validate node

        async def gold(sql: str) -> QueryResult:
            verdict = validate_sql(sql, allowed_tables=source.allowed_tables, max_rows=max_rows)
            if not verdict.ok:
                raise ValueError(f"gold SQL rejected by the validator: {verdict.reason}")
            return await executor.execute_async(verdict)

        llm: LLMProvider = oracle_llm(items) if oracle else create_llm(settings, res.client)
        deps = AgentDeps(
            llm=llm,
            retriever=res.retriever,
            executor=executor,
            allowed_tables=source.allowed_tables,
        )
        graph = build_graph(deps)
        meta: dict[str, Any] = {
            "provider": llm.name,
            "model": f"{llm.model} (oracle)" if oracle else llm.model,
            "embedder": res.embedder.model,
            "datasets": [path.name for path in datasets],
            "ids": ids.name if ids else None,
            "items": len(items),
            "max_repairs": MAX_REPAIRS,
        }
        previous = load_results(resume_from, meta) if resume_from else []

        async def agent(question: str) -> AgentState:
            return await run_agent(graph, question)

        results = await run_eval(
            items, agent, gold, progress, previous, max_transient_streak=MAX_TRANSIENT_STREAK
        )
    meta["pending"] = pending(items, results)
    meta["generated_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    return build_report(results, meta)


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Execution accuracy of the text-to-SQL agent.")
    parser.add_argument("--dataset", type=Path, action="append", help="dataset JSON (repeatable)")
    parser.add_argument("--ids", type=Path, help="JSON list of item ids to evaluate (a subset)")
    parser.add_argument("--limit", type=int, help="evaluate only the first N items")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="report directory")
    parser.add_argument("--oracle", action="store_true", help="fake LLM that returns the gold SQL")
    parser.add_argument(
        "--resume", action="store_true", help="keep finished items of the report in --out"
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    args = parse_args(argv)
    datasets = args.dataset or list(DEFAULT_DATASETS)
    resume_from = args.out / f"{REPORT_NAME}.json" if args.resume else None
    report = asyncio.run(
        run(
            get_settings(),
            datasets,
            limit=args.limit,
            oracle=args.oracle,
            ids=args.ids,
            resume_from=resume_from,
        )
    )
    json_path, md_path = write_report(report, args.out)
    m = report.overall
    print(
        f"execution accuracy {m.execution_accuracy:.1%} on {m.items} items "
        f"(valid SQL {m.valid_sql_rate:.1%}, blocked {m.blocked_rate:.1%})\n"
        f"wrote {json_path} and {md_path}"
    )
    if report.meta["pending"]:
        print(f"{report.meta['pending']} items pending (provider quota?): re-run with --resume")


if __name__ == "__main__":
    main()
