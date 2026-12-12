"""Integration tests for the safe executor against the seeded analytics DB.

Skipped when the DB is unreachable. Some tests build a passing `Verdict` by hand to simulate a
validator bypass: they prove the execution layer holds on its own (defense in depth).
"""

import json
import time

import psycopg
import pytest

from quarry_api.config import Settings
from quarry_api.sql.executor import (
    ErrorKind,
    ExecutionError,
    ExecutionLimits,
    SafeExecutor,
    Truncation,
)
from quarry_api.sql.validator import Verdict, validate_sql

pytestmark = pytest.mark.integration

WRITES = [
    "INSERT INTO categories (category_id, name) VALUES (9999, 'hacked')",
    "UPDATE orders SET total_amount = 0",
    "DELETE FROM customers",
    "TRUNCATE order_items",
    "DROP TABLE payments",
    "CREATE TABLE stolen (id int)",
    "WITH gone AS (DELETE FROM payments RETURNING 1) SELECT count(*) FROM gone",
]


def bypass(sql: str) -> Verdict:
    """A 'passing' verdict that never went through the validator."""
    return Verdict(ok=True, reason="ok", sql=sql)


def valid(sql: str) -> Verdict:
    verdict = validate_sql(sql)
    assert verdict.ok, verdict.reason
    return verdict


@pytest.fixture(scope="module")
def settings() -> Settings:
    settings = Settings()
    try:
        psycopg.connect(settings.analytics_conninfo()).close()
    except psycopg.OperationalError:
        pytest.skip("analytics DB not reachable or not seeded (run the seed, see docs)")
    return settings


@pytest.fixture
def executor(settings: Settings) -> SafeExecutor:
    return SafeExecutor.from_settings(settings)


@pytest.fixture
def admin_executor(settings: Settings) -> SafeExecutor:
    """Executor on the admin (write-capable) user: only the read-only transaction protects it."""
    return SafeExecutor(settings.analytics_conninfo(admin=True))


def test_runs_validated_query(executor: SafeExecutor) -> None:
    result = executor.execute(valid("SELECT category_id, name FROM categories ORDER BY 1"))
    assert result.columns == ("category_id", "name")
    assert result.row_count > 0 and result.rows[0][0] == 1
    assert result.truncated is None
    assert result.elapsed_ms >= 0


async def test_async_wrapper(executor: SafeExecutor) -> None:
    result = await executor.execute_async(valid("SELECT count(*) AS n FROM orders"))
    assert result.columns == ("n",) and result.rows[0][0] > 0


@pytest.mark.parametrize("statement", WRITES)
def test_writes_fail_for_read_only_role(executor: SafeExecutor, statement: str) -> None:
    with pytest.raises(ExecutionError) as info:
        executor.execute(bypass(statement))
    assert info.value.kind in {ErrorKind.READ_ONLY, ErrorKind.PERMISSION}


@pytest.mark.parametrize("statement", WRITES)
def test_read_only_transaction_blocks_writes_even_for_admin(
    admin_executor: SafeExecutor, statement: str
) -> None:
    with pytest.raises(ExecutionError) as info:
        admin_executor.execute(bypass(statement))
    assert info.value.kind is ErrorKind.READ_ONLY
    assert info.value.message == "Only read-only SELECT queries are allowed."


def test_admin_data_is_untouched(admin_executor: SafeExecutor) -> None:
    result = admin_executor.execute(valid("SELECT count(*) FROM categories WHERE name = 'hacked'"))
    assert result.rows == [(0,)]


def test_transaction_cannot_be_switched_to_read_write(admin_executor: SafeExecutor) -> None:
    with pytest.raises(ExecutionError):
        admin_executor.execute(bypass("SET TRANSACTION READ WRITE"))


def test_stacked_statements_are_rejected_by_the_server(admin_executor: SafeExecutor) -> None:
    with pytest.raises(ExecutionError) as info:
        admin_executor.execute(bypass("SELECT 1; DELETE FROM payments"))
    assert info.value.kind is ErrorKind.SYNTAX


def test_timeout_aborts_query(settings: Settings) -> None:
    executor = SafeExecutor(
        settings.analytics_conninfo(), ExecutionLimits(statement_timeout_ms=200)
    )
    started = time.perf_counter()
    with pytest.raises(ExecutionError) as info:
        executor.execute(bypass("SELECT pg_sleep(5)"))
    assert time.perf_counter() - started < 3
    assert info.value.kind is ErrorKind.TIMEOUT
    assert "200 ms" in info.value.message and info.value.repairable


def test_row_cap_truncates(settings: Settings) -> None:
    executor = SafeExecutor(settings.analytics_conninfo(), ExecutionLimits(max_rows=5))
    result = executor.execute(bypass("SELECT * FROM orders"))  # no LIMIT: the cap must hold
    assert result.row_count == 5 and result.truncated is Truncation.ROW_LIMIT


def test_result_at_exactly_the_cap_is_not_truncated(settings: Settings) -> None:
    executor = SafeExecutor(settings.analytics_conninfo(), ExecutionLimits(max_rows=5))
    result = executor.execute(valid("SELECT * FROM categories ORDER BY 1 LIMIT 5"))
    assert result.row_count == 5 and result.truncated is None


def test_size_cap_truncates(settings: Settings) -> None:
    executor = SafeExecutor(settings.analytics_conninfo(), ExecutionLimits(max_result_bytes=2_000))
    result = executor.execute(bypass("SELECT * FROM customers"))
    assert result.truncated is Truncation.SIZE_LIMIT
    assert 0 < result.row_count < 100
    assert sum(len(json.dumps(row, default=str)) for row in result.rows) <= 2_000


def test_cap_cancels_huge_query_instead_of_reading_it_all(settings: Settings) -> None:
    executor = SafeExecutor(
        settings.analytics_conninfo(), ExecutionLimits(max_rows=10, statement_timeout_ms=5_000)
    )
    started = time.perf_counter()
    result = executor.execute(bypass("SELECT * FROM order_items a CROSS JOIN order_items b"))
    assert result.truncated is Truncation.ROW_LIMIT
    assert time.perf_counter() - started < 3


def test_explain_returns_cost_estimate(executor: SafeExecutor) -> None:
    simple = executor.explain(valid("SELECT * FROM categories"))
    joined = executor.explain(
        valid(
            "SELECT c.name, sum(oi.quantity) FROM order_items oi "
            "JOIN products p ON p.product_id = oi.product_id "
            "JOIN categories c ON c.category_id = p.category_id GROUP BY c.name"
        )
    )
    assert simple.total_cost > 0 and simple.plan_rows > 0 and simple.node_type
    assert joined.total_cost > simple.total_cost


async def test_explain_does_not_run_the_query(executor: SafeExecutor) -> None:
    started = time.perf_counter()
    estimate = await executor.explain_async(bypass("SELECT pg_sleep(10)"))
    assert time.perf_counter() - started < 3 and estimate.total_cost >= 0


@pytest.mark.parametrize(
    ("sql", "kind", "fragment"),
    [
        ("SELECT nope FROM orders", ErrorKind.UNDEFINED_COLUMN, 'column "nope" does not exist'),
        ("SELECT * FROM nope", ErrorKind.UNDEFINED_TABLE, 'relation "nope" does not exist'),
        ("SELECT * FROM payment_tokens", ErrorKind.PERMISSION, "Permission denied"),
        ("SELECT 1/0", ErrorKind.DATA, "division by zero"),
        ("SELECT 'abc'::int", ErrorKind.DATA, "invalid input syntax"),
        ("SELECT no_such_fn(1)", ErrorKind.UNDEFINED_FUNCTION, "explicit casts"),
        (
            "SELECT order_id FROM orders JOIN payments ON payments.order_id = orders.order_id",
            ErrorKind.AMBIGUOUS_COLUMN,
            "table alias",
        ),
        ("SELECT status, count(*) FROM orders", ErrorKind.INVALID_QUERY, "GROUP BY"),
        ("SELEC 1", ErrorKind.SYNTAX, "Syntax error"),
    ],
)
def test_db_errors_map_to_short_messages(
    executor: SafeExecutor, sql: str, kind: ErrorKind, fragment: str
) -> None:
    with pytest.raises(ExecutionError) as info:
        executor.execute(bypass(sql))
    error = info.value
    assert error.kind is kind and error.repairable
    assert fragment in error.message
    assert len(error.message) <= 250 and "\n" not in error.message
    assert sql not in error.message
