"""Recall of schema retrieval against gold queries (question + gold SQL).

Usage (from apps/api, app DB up and catalog refreshed):
``uv run python -m quarry_api.catalog.retrieval_eval [path/to/gold.json]``

The gold tables/columns are read from the gold SQL with sqlglot, so the gold set is just question +
SQL. Gold SQL must qualify every column with its table name (no aliases) for that to be exact.
Recall is what matters here: a missing table makes correct SQL impossible, an extra one only costs
prompt tokens (reported as the average number of tables retrieved).
"""

import asyncio
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import sqlglot
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlglot import exp

from quarry_api.catalog.retrieval import RetrievedSchema, SchemaRetriever, load_catalog
from quarry_api.config import Settings, get_settings
from quarry_api.db import create_engine
from quarry_api.providers.factory import create_embedder, create_http_client

DEFAULT_GOLD_PATH = Path(__file__).resolve().parents[3] / "evals" / "schema_retrieval_gold.json"


@dataclass(frozen=True)
class GoldQuery:
    question: str
    sql: str
    tables: frozenset[str]
    columns: frozenset[str]  # "table.column"


@dataclass(frozen=True)
class Miss:
    question: str
    tables: frozenset[str]
    columns: frozenset[str]


@dataclass(frozen=True)
class RecallReport:
    queries: int
    table_recall: float  # micro-averaged over all gold tables
    column_recall: float  # micro-averaged over all gold columns
    all_tables_rate: float  # share of questions where every gold table was retrieved
    avg_tables: float
    misses: tuple[Miss, ...]

    def format(self) -> str:
        lines = [
            f"queries:          {self.queries}",
            f"table recall:     {self.table_recall:.1%}",
            f"column recall:    {self.column_recall:.1%}",
            f"all tables found: {self.all_tables_rate:.1%}",
            f"avg tables:       {self.avg_tables:.2f}",
        ]
        for miss in self.misses:
            missing = sorted(miss.tables) + sorted(miss.columns)
            lines.append(f"  MISS {miss.question!r}: {', '.join(missing)}")
        return "\n".join(lines)


def gold_refs(sql: str) -> tuple[frozenset[str], frozenset[str]]:
    """Tables and qualified columns referenced by a gold query."""
    tree = sqlglot.parse_one(sql, read="postgres")
    tables = frozenset(t.name for t in tree.find_all(exp.Table))
    columns: set[str] = set()
    for column in tree.find_all(exp.Column):
        if column.table not in tables:
            raise ValueError(f"gold SQL column {column.sql()!r} must be qualified by its table")
        columns.add(f"{column.table}.{column.name}")
    return tables, frozenset(columns)


def load_gold(path: Path = DEFAULT_GOLD_PATH) -> list[GoldQuery]:
    items = json.loads(path.read_text(encoding="utf-8"))
    gold = []
    for item in items:
        tables, columns = gold_refs(item["sql"])
        gold.append(GoldQuery(item["question"], item["sql"], tables, columns))
    return gold


def evaluate(gold: Sequence[GoldQuery], retrieved: Sequence[RetrievedSchema]) -> RecallReport:
    table_hits = table_total = column_hits = column_total = complete = 0
    misses = []
    for query, schema in zip(gold, retrieved, strict=True):
        missing_tables = query.tables - schema.table_names
        missing_columns = query.columns - schema.column_names
        table_hits += len(query.tables) - len(missing_tables)
        table_total += len(query.tables)
        column_hits += len(query.columns) - len(missing_columns)
        column_total += len(query.columns)
        complete += not missing_tables
        if missing_tables or missing_columns:
            misses.append(Miss(query.question, missing_tables, missing_columns))
    n = len(gold)
    return RecallReport(
        queries=n,
        table_recall=table_hits / table_total if table_total else 1.0,
        column_recall=column_hits / column_total if column_total else 1.0,
        all_tables_rate=complete / n if n else 1.0,
        avg_tables=sum(len(s.tables) for s in retrieved) / n if n else 0.0,
        misses=tuple(misses),
    )


async def run_eval(retriever: SchemaRetriever, gold: Sequence[GoldQuery]) -> RecallReport:
    retrieved = [await retriever.retrieve(query.question) for query in gold]
    return evaluate(gold, retrieved)


async def run(settings: Settings, gold_path: Path) -> RecallReport:
    gold = load_gold(gold_path)
    engine = create_engine(settings)
    try:
        async with (
            async_sessionmaker(engine)() as session,
            create_http_client(settings) as client,
        ):
            embedder = create_embedder(settings, client)
            catalog = await load_catalog(session, embedder.model)
            return await run_eval(SchemaRetriever(catalog, embedder), gold)
    finally:
        await engine.dispose()


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_GOLD_PATH
    report = asyncio.run(run(get_settings(), path))
    print(report.format())


if __name__ == "__main__":
    main()
