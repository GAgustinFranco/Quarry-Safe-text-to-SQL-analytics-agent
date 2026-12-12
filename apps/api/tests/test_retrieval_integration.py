"""Schema retrieval against the real demo schema and the stored catalog; skips when a DB is down.

The app DB part runs in a rolled-back transaction, so the real catalog is left untouched.
"""

from collections.abc import AsyncIterator

import psycopg
import pytest
from catalog_fixtures import SNAPSHOT
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from quarry_api.analytics.seed import ALLOWED_TABLES
from quarry_api.catalog.introspect import introspect
from quarry_api.catalog.models import Base
from quarry_api.catalog.refresh import refresh_catalog
from quarry_api.catalog.retrieval import (
    CatalogError,
    SchemaRetriever,
    build_catalog,
    load_catalog,
)
from quarry_api.catalog.retrieval_eval import load_gold, run_eval
from quarry_api.config import Settings
from quarry_api.db import create_engine, ping
from quarry_api.providers.embeddings import FakeEmbedder

pytestmark = pytest.mark.integration


async def test_recall_on_gold_queries_over_the_demo_schema() -> None:
    try:
        with psycopg.connect(Settings().analytics_conninfo()) as conn:
            snapshot = introspect(conn, ALLOWED_TABLES)
    except psycopg.OperationalError:
        pytest.skip("analytics DB not reachable or not seeded (run the seed, see docs)")
    embedder = FakeEmbedder()
    retriever = SchemaRetriever(await build_catalog(snapshot, embedder), embedder)

    report = await run_eval(retriever, load_gold())

    # Recall floor with the fake (hashing) embedder; a real embedder should only do better.
    assert report.table_recall == 1.0
    assert report.column_recall >= 0.9
    assert report.avg_tables <= 4


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    settings = Settings(environment="test", app_db_connect_timeout_s=2)
    engine = create_engine(settings)
    if not await ping(engine):
        await engine.dispose()
        pytest.skip("app DB not reachable (run `docker compose up -d app-db`)")
    async with engine.connect() as conn:
        transaction = await conn.begin()
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text("DELETE FROM catalog_tables"))
        async with AsyncSession(bind=conn, join_transaction_mode="create_savepoint") as s:
            yield s
        await transaction.rollback()
    await engine.dispose()


async def test_load_catalog_matches_the_in_memory_build(session: AsyncSession) -> None:
    embedder = FakeEmbedder()
    await refresh_catalog(session, SNAPSHOT, embedder)

    stored = await load_catalog(session, embedder.model)
    built = await build_catalog(SNAPSHOT, embedder)

    assert [t.name for t in stored.tables] == ["customers", "orders"]
    orders, expected = stored.table("orders"), built.table("orders")
    assert orders.foreign_keys == expected.foreign_keys
    assert [c.document for c in orders.columns] == [c.document for c in expected.columns]
    assert orders.embedding == pytest.approx(expected.embedding, abs=1e-6)  # float32 storage
    schema = await SchemaRetriever(stored, embedder, top_tables=1).retrieve("order status")
    assert schema.tables[0].name == "orders" and "customers" in schema.table_names


async def test_load_catalog_rejects_empty_or_other_model(session: AsyncSession) -> None:
    with pytest.raises(CatalogError, match="empty"):
        await load_catalog(session, FakeEmbedder.model)
    await refresh_catalog(session, SNAPSHOT, FakeEmbedder())
    with pytest.raises(CatalogError, match="nomic-embed-text"):
        await load_catalog(session, "nomic-embed-text")
