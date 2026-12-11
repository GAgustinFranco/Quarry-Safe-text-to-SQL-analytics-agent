"""Catalog against real DBs from env/.env (docker compose); each part skips when its DB is down.

Introspection reads the seeded analytics DB as the read-only role. Refresh runs on the app DB
inside a transaction that is rolled back, so the real catalog is left untouched.
"""

from collections.abc import AsyncIterator, Iterator
from dataclasses import replace

import psycopg
import pytest
from catalog_fixtures import SNAPSHOT
from psycopg.rows import TupleRow
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from quarry_api.analytics.seed import ALLOWED_TABLES
from quarry_api.catalog.introspect import TableInfo, introspect
from quarry_api.catalog.models import Base, CatalogColumn, CatalogTable
from quarry_api.catalog.refresh import refresh_catalog
from quarry_api.config import Settings
from quarry_api.db import create_engine, ping
from quarry_api.providers.embeddings import FakeEmbedder

pytestmark = pytest.mark.integration


# --- introspection (analytics DB) -------------------------------------------------------------


@pytest.fixture(scope="module")
def analytics_conn() -> Iterator[psycopg.Connection[TupleRow]]:
    try:
        conn = psycopg.connect(Settings().analytics_conninfo())
    except psycopg.OperationalError:
        pytest.skip("analytics DB not reachable or not seeded (run the seed, see docs)")
    with conn:
        yield conn


@pytest.fixture(scope="module")
def snapshot(analytics_conn: psycopg.Connection[TupleRow]) -> dict[str, TableInfo]:
    return {table.name: table for table in introspect(analytics_conn, ALLOWED_TABLES)}


def test_introspection_covers_exactly_the_allow_list(snapshot: dict[str, TableInfo]) -> None:
    assert set(snapshot) == set(ALLOWED_TABLES)
    targets = {fk.target_table for table in snapshot.values() for fk in table.foreign_keys}
    assert targets <= set(ALLOWED_TABLES)


def test_introspection_reads_comments_keys_and_fks(snapshot: dict[str, TableInfo]) -> None:
    orders = snapshot["orders"]
    assert orders.description is not None and orders.description.startswith("One row per order")
    columns = {column.name: column for column in orders.columns}
    assert columns["order_id"].is_primary_key and not columns["status"].is_primary_key
    assert columns["total_amount"].data_type == "numeric(12,2)"
    assert columns["total_amount"].description is not None
    assert [(fk.source_columns, fk.target_table) for fk in orders.foreign_keys] == [
        (("customer_id",), "customers")
    ]
    assert [fk.target_table for fk in snapshot["categories"].foreign_keys] == ["categories"]


def test_introspection_samples_only_categorical_text(snapshot: dict[str, TableInfo]) -> None:
    orders = {column.name: column for column in snapshot["orders"].columns}
    assert orders["status"].sample_values == (
        "cancelled",
        "delivered",
        "paid",
        "pending",
        "refunded",
        "shipped",
    )
    assert orders["total_amount"].sample_values == ()
    customers = {column.name: column for column in snapshot["customers"].columns}
    for pii in ("email", "first_name", "last_name"):
        assert customers[pii].sample_values == ()


# --- refresh (app DB) -------------------------------------------------------------------------


class OtherModelEmbedder(FakeEmbedder):
    model = "fake-hash-v2"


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


async def _columns(session: AsyncSession) -> dict[str, CatalogColumn]:
    session.expire_all()
    rows = await session.execute(select(CatalogTable.name, CatalogColumn).join(CatalogColumn.table))
    return {f"{table}.{column.name}": column for table, column in rows}


async def test_refresh_stores_catalog_with_embeddings(session: AsyncSession) -> None:
    stats = await refresh_catalog(session, SNAPSHOT, FakeEmbedder())

    assert (stats.tables, stats.columns, stats.foreign_keys) == (2, 5, 1)
    assert stats.embedded == 7 and stats.removed == 0
    orders = await session.scalar(select(CatalogTable).where(CatalogTable.name == "orders"))
    assert orders is not None and orders.description == "One row per order."
    await session.refresh(orders, ["foreign_keys"])
    assert [(fk.target_table, fk.source_columns) for fk in orders.foreign_keys] == [
        ("customers", ["customer_id"])
    ]
    columns = await _columns(session)
    status = columns["orders.status"]
    assert status.sample_values == ["paid", "pending"]
    (expected,) = await FakeEmbedder().embed([status.document])
    assert status.embedding == pytest.approx(expected, abs=1e-6)  # stored as float32


async def test_refresh_is_idempotent(session: AsyncSession) -> None:
    await refresh_catalog(session, SNAPSHOT, FakeEmbedder())
    before = {name: (c.id, c.updated_at) for name, c in (await _columns(session)).items()}

    stats = await refresh_catalog(session, SNAPSHOT, FakeEmbedder())

    assert stats.embedded == 0 and stats.removed == 0
    after = {name: (c.id, c.updated_at) for name, c in (await _columns(session)).items()}
    assert after == before


async def test_refresh_reembeds_only_changes_and_removes_stale_rows(
    session: AsyncSession,
) -> None:
    await refresh_catalog(session, SNAPSHOT, FakeEmbedder())
    customers, orders = SNAPSHOT
    changed = replace(
        orders,
        columns=(orders.columns[0], replace(orders.columns[2], description="Lifecycle state.")),
        foreign_keys=(),
    )

    stats = await refresh_catalog(session, [changed], FakeEmbedder())

    # orders table doc changed (columns, joins) and status doc changed; order_id did not.
    assert stats.embedded == 2
    assert stats.removed == 2  # the customers table and orders.customer_id
    assert set(await _columns(session)) == {"orders.order_id", "orders.status"}
    fk_count = await session.scalar(text("SELECT count(*) FROM catalog_foreign_keys"))
    assert fk_count == 0


async def test_refresh_reembeds_everything_when_the_model_changes(session: AsyncSession) -> None:
    await refresh_catalog(session, SNAPSHOT, FakeEmbedder())
    stats = await refresh_catalog(session, SNAPSHOT, OtherModelEmbedder())
    assert stats.embedded == 7
