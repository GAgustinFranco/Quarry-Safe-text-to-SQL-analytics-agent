"""Proves the agent's read-only role cannot write or read non-allow-listed objects.

Runs against the seeded analytics DB from env/.env; skipped when it is not reachable or not seeded.
"""

from collections.abc import Iterator

import psycopg
import pytest
from psycopg import errors, sql
from psycopg.rows import TupleRow

from quarry_api.analytics.seed import ALLOWED_TABLES
from quarry_api.config import Settings

pytestmark = pytest.mark.integration

WRITES = [
    "INSERT INTO categories (category_id, name) VALUES (9999, 'hacked')",
    "UPDATE orders SET total_amount = 0",
    "DELETE FROM customers",
    "TRUNCATE order_items",
    "DROP TABLE payments",
    "ALTER TABLE products ADD COLUMN pwned text",
    "CREATE TABLE stolen (id int)",
    "CREATE TEMP TABLE scratch (id int)",
    "CREATE SCHEMA evil",
    "GRANT SELECT ON payment_tokens TO PUBLIC",
    "COPY customers TO '/tmp/customers.csv'",
]
RESTRICTED_READS = [
    "SELECT * FROM payment_tokens",
    "SELECT * FROM internal.employees",
    "SELECT pg_read_file('/etc/passwd')",
]


@pytest.fixture(scope="module")
def conninfo() -> str:
    """Probe once per module so an unreachable DB skips fast instead of timing out per test."""
    info = Settings().analytics_conninfo()
    try:
        psycopg.connect(info).close()
    except psycopg.OperationalError:
        pytest.skip("analytics DB not reachable or not seeded (run the seed, see docs)")
    return info


@pytest.fixture
def conn(conninfo: str) -> Iterator[psycopg.Connection[TupleRow]]:
    # Fresh session per test: some tests change session settings.
    with psycopg.connect(conninfo, autocommit=True) as connection:
        yield connection


@pytest.mark.parametrize("table", ALLOWED_TABLES)
def test_can_select_allow_listed_tables(conn: psycopg.Connection[TupleRow], table: str) -> None:
    row = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))).fetchone()
    assert row is not None and isinstance(row[0], int) and row[0] > 0


@pytest.mark.parametrize("statement", RESTRICTED_READS)
def test_cannot_read_restricted_objects(conn: psycopg.Connection[TupleRow], statement: str) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        conn.execute(statement.encode())


def test_sessions_are_read_only_by_default(conn: psycopg.Connection[TupleRow]) -> None:
    row = conn.execute("SHOW default_transaction_read_only").fetchone()
    assert row == ("on",)
    with pytest.raises(errors.ReadOnlySqlTransaction):
        conn.execute("UPDATE orders SET total_amount = 0")


@pytest.mark.parametrize("statement", WRITES)
def test_writes_fail_even_after_disabling_read_only_mode(
    conn: psycopg.Connection[TupleRow], statement: str
) -> None:
    # The read-only default is user-settable, so privileges must block writes on their own.
    conn.execute("SET default_transaction_read_only = off")
    with pytest.raises(errors.InsufficientPrivilege):
        conn.execute(statement.encode())


def test_role_has_no_elevated_attributes(conn: psycopg.Connection[TupleRow]) -> None:
    row = conn.execute(
        "SELECT rolsuper, rolcreatedb, rolcreaterole, rolinherit, rolreplication, rolbypassrls"
        " FROM pg_roles WHERE rolname = current_user"
    ).fetchone()
    assert row == (False, False, False, False, False, False)


def test_select_grants_match_the_allow_list(conn: psycopg.Connection[TupleRow]) -> None:
    rows = conn.execute(
        "SELECT table_schema || '.' || table_name, privilege_type"
        " FROM information_schema.table_privileges WHERE grantee = current_user"
    ).fetchall()
    assert sorted(rows) == sorted((f"public.{t}", "SELECT") for t in ALLOWED_TABLES)
