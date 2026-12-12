"""The read-only check against real roles on the seeded analytics DB (skipped when unreachable).

The demo DB stands in for a bring-your-own database: `ANALYTICS_SOURCE=external` settings point at
it with an explicit allow-list, and the same validator and executor run the agent's SQL.
"""

import uuid
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import sql

from quarry_api.analytics.datasource import (
    EXTERNAL_WARNINGS,
    UnsafeDataSource,
    check_read_only,
    ensure_read_only,
    inspect_datasource,
)
from quarry_api.analytics.seed import ALLOWED_TABLES
from quarry_api.config import Settings
from quarry_api.sql.executor import SafeExecutor
from quarry_api.sql.validator import Violation, validate_sql

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def settings() -> Settings:
    settings = Settings()
    try:
        psycopg.connect(settings.analytics_conninfo()).close()
    except psycopg.OperationalError:
        pytest.skip("analytics DB not reachable or not seeded (run the seed, see docs)")
    return settings


@pytest.fixture
def external(settings: Settings) -> Settings:
    return settings.model_copy(
        update={"analytics_source": "external", "analytics_allowed_tables": "orders,customers"}
    )


@pytest.fixture
def writer_conninfo(settings: Settings) -> Iterator[str]:
    """A throwaway login that can SELECT orders but also UPDATE customers (a careless BYO role)."""
    role = f"byo_writer_{uuid.uuid4().hex[:8]}"
    password = uuid.uuid4().hex
    ident = sql.Identifier(role)
    with psycopg.connect(settings.analytics_conninfo(admin=True), autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(ident, sql.Literal(password))
        )
        database = sql.Identifier(settings.analytics_db_name)
        admin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, ident))
        admin.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(ident))
        admin.execute(sql.SQL("GRANT SELECT ON orders TO {}").format(ident))
        admin.execute(sql.SQL("GRANT UPDATE (city) ON customers TO {}").format(ident))
        try:
            yield psycopg.conninfo.make_conninfo(
                settings.analytics_conninfo(), user=role, password=password
            )
        finally:
            admin.execute(sql.SQL("DROP OWNED BY {}").format(ident))
            admin.execute(sql.SQL("DROP ROLE {}").format(ident))


def test_demo_read_only_role_passes(settings: Settings) -> None:
    info = inspect_datasource(settings)
    assert info.report.failures == ()
    assert info.kind == "demo" and info.allowed_tables == ALLOWED_TABLES
    ensure_read_only(info)


def test_admin_role_fails(settings: Settings) -> None:
    with psycopg.connect(settings.analytics_conninfo(admin=True)) as conn:
        report = check_read_only(conn, ALLOWED_TABLES)
    assert not report.ok
    assert any("write privileges" in failure for failure in report.failures)


def test_column_level_write_grant_fails(writer_conninfo: str) -> None:
    with psycopg.connect(writer_conninfo) as conn:
        report = check_read_only(conn, ("orders",))
    assert report.failures == ("Role has write privileges on: public.customers.",)


def test_unreadable_allow_listed_table_fails(external: Settings) -> None:
    hidden = external.model_copy(update={"analytics_allowed_tables": "orders,payment_tokens"})
    info = inspect_datasource(hidden)
    assert info.report.failures == (
        "Allow-listed tables not found or not readable: payment_tokens.",
    )
    with pytest.raises(UnsafeDataSource):
        ensure_read_only(info)


def test_external_source_is_verified_and_warned(external: Settings) -> None:
    info = inspect_datasource(external)
    assert info.report.ok
    assert info.kind == "external" and info.allowed_tables == ("orders", "customers")
    assert info.warnings[: len(EXTERNAL_WARNINGS)] == EXTERNAL_WARNINGS


def test_same_validator_and_executor_apply_to_the_external_source(external: Settings) -> None:
    info = inspect_datasource(external)
    executor = SafeExecutor.from_settings(external)
    verdict = validate_sql(
        "SELECT count(*) FROM orders JOIN customers USING (customer_id)",
        allowed_tables=info.allowed_tables,
    )
    result = executor.execute(verdict)
    assert result.rows[0][0] > 0
    blocked = validate_sql("SELECT * FROM products", allowed_tables=info.allowed_tables)
    assert blocked.violation is Violation.TABLE_NOT_ALLOWED
    with pytest.raises(ValueError, match="did not pass validation"):
        executor.execute(blocked)
