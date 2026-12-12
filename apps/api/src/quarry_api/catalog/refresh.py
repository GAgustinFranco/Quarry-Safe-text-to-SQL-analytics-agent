"""Build embeddable documents from a schema snapshot and sync them into the app DB catalog.

Usage (from apps/api, both DBs up and migrated): ``uv run python -m quarry_api.catalog.refresh``

Refresh is idempotent: rows are matched by name, and a row is re-embedded only when the hash of its
document (plus the embedding model) changes. Running it twice writes nothing the second time.
"""

import asyncio
import hashlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass

import httpx
import psycopg
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from quarry_api.analytics.datasource import allowed_tables, ensure_read_only, inspect_datasource
from quarry_api.catalog.introspect import ColumnInfo, TableInfo, introspect
from quarry_api.catalog.models import CatalogColumn, CatalogForeignKey, CatalogTable
from quarry_api.config import Settings, get_settings
from quarry_api.db import create_engine
from quarry_api.logging_config import configure_logging
from quarry_api.providers.embeddings import Embedder
from quarry_api.providers.factory import create_embedder

logger = logging.getLogger(__name__)

EMBED_BATCH_SIZE = 32


@dataclass(frozen=True)
class RefreshStats:
    tables: int
    columns: int
    foreign_keys: int
    embedded: int
    removed: int


def table_document(table: TableInfo) -> str:
    lines = [f"Table {table.name}: {table.description or 'no description'}"]
    lines.append("Columns: " + ", ".join(column.name for column in table.columns))
    for fk in table.foreign_keys:
        source = ", ".join(f"{table.name}.{c}" for c in fk.source_columns)
        target = ", ".join(f"{fk.target_table}.{c}" for c in fk.target_columns)
        lines.append(f"Joins {fk.target_table} on {source} = {target}")
    return "\n".join(lines)


def column_document(table: TableInfo, column: ColumnInfo) -> str:
    flags = ["primary key"] if column.is_primary_key else []
    flags.append("nullable" if column.is_nullable else "not null")
    lines = [f"Column {table.name}.{column.name} ({column.data_type}, {', '.join(flags)})"]
    if column.description:
        lines.append(column.description)
    for fk in table.foreign_keys:
        if column.name in fk.source_columns:
            target = fk.target_columns[fk.source_columns.index(column.name)]
            lines.append(f"References {fk.target_table}.{target}")
    if column.sample_values:
        lines.append("Values: " + ", ".join(column.sample_values))
    return "\n".join(lines)


def content_hash(model: str, document: str) -> str:
    return hashlib.sha256(f"{model}\n{document}".encode()).hexdigest()


async def _embed(embedder: Embedder, documents: Sequence[str]) -> list[list[float]]:
    vectors: list[list[float]] = []
    for start in range(0, len(documents), EMBED_BATCH_SIZE):
        vectors.extend(await embedder.embed(documents[start : start + EMBED_BATCH_SIZE]))
    return vectors


async def refresh_catalog(
    session: AsyncSession, snapshot: Sequence[TableInfo], embedder: Embedder
) -> RefreshStats:
    """Sync the catalog with `snapshot`. Flushes but does not commit: the caller owns the commit."""
    result = await session.scalars(
        select(CatalogTable).options(
            selectinload(CatalogTable.columns), selectinload(CatalogTable.foreign_keys)
        )
    )
    existing = {row.name: row for row in result}
    removed = 0

    for name in existing.keys() - {table.name for table in snapshot}:
        await session.delete(existing.pop(name))
        removed += 1

    # Pass 1: build documents, collect the ones whose hash changed, embed them in batches.
    pending: list[tuple[CatalogTable | CatalogColumn, str, str]] = []
    for info in snapshot:
        table = existing.get(info.name)
        if table is None:
            table = CatalogTable(name=info.name, columns=[], foreign_keys=[])
            session.add(table)
            existing[info.name] = table
        table.description = info.description
        _queue(pending, table, table_document(info), embedder.model)

        current = {column.name: column for column in table.columns}
        for gone in current.keys() - {column.name for column in info.columns}:
            table.columns.remove(current.pop(gone))
            removed += 1
        for position, column_info in enumerate(info.columns, start=1):
            column = current.get(column_info.name)
            if column is None:
                column = CatalogColumn(name=column_info.name)
                table.columns.append(column)
            column.position = position
            column.data_type = column_info.data_type
            column.is_nullable = column_info.is_nullable
            column.is_primary_key = column_info.is_primary_key
            column.description = column_info.description
            column.sample_values = list(column_info.sample_values)
            _queue(pending, column, column_document(info, column_info), embedder.model)

        _sync_foreign_keys(table, info)

    vectors = await _embed(embedder, [document for _, document, _ in pending])
    for (row, document, digest), vector in zip(pending, vectors, strict=True):
        row.document, row.content_hash, row.embedding = document, digest, vector

    await session.flush()
    return RefreshStats(
        tables=len(snapshot),
        columns=sum(len(t.columns) for t in snapshot),
        foreign_keys=sum(len(t.foreign_keys) for t in snapshot),
        embedded=len(pending),
        removed=removed,
    )


def _queue(
    pending: list[tuple[CatalogTable | CatalogColumn, str, str]],
    row: CatalogTable | CatalogColumn,
    document: str,
    model: str,
) -> None:
    digest = content_hash(model, document)
    if getattr(row, "content_hash", None) != digest:
        pending.append((row, document, digest))


def _sync_foreign_keys(table: CatalogTable, info: TableInfo) -> None:
    def key(name: str, src: Sequence[str], target: str, dst: Sequence[str]) -> tuple[object, ...]:
        return (name, tuple(src), target, tuple(dst))

    wanted = {
        key(fk.name, fk.source_columns, fk.target_table, fk.target_columns)
        for fk in info.foreign_keys
    }
    stored = {
        key(fk.name, fk.source_columns, fk.target_table, fk.target_columns)
        for fk in table.foreign_keys
    }
    if wanted == stored:
        return
    table.foreign_keys.clear()
    for fk in info.foreign_keys:
        table.foreign_keys.append(
            CatalogForeignKey(
                name=fk.name,
                source_columns=list(fk.source_columns),
                target_table=fk.target_table,
                target_columns=list(fk.target_columns),
            )
        )


def _snapshot(settings: Settings) -> list[TableInfo]:
    # Same gate as the agent: never read (and embed) a source whose role is not read-only.
    ensure_read_only(inspect_datasource(settings))
    with psycopg.connect(settings.analytics_conninfo()) as conn:
        return introspect(conn, allowed_tables(settings))


async def run(settings: Settings) -> RefreshStats:
    snapshot = await asyncio.to_thread(_snapshot, settings)
    engine = create_engine(settings)
    try:
        sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
        async with (
            sessionmaker() as session,
            httpx.AsyncClient(timeout=settings.ollama_timeout_s) as client,
        ):
            stats = await refresh_catalog(session, snapshot, create_embedder(settings, client))
            await session.commit()
    finally:
        await engine.dispose()
    return stats


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    stats = asyncio.run(run(settings))
    logger.info("catalog refreshed", extra={"stats": stats.__dict__})


if __name__ == "__main__":
    main()
