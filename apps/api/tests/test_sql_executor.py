"""Unit tests for the safe executor that need no database."""

import pytest
from psycopg import conninfo, errors

from quarry_api.sql.executor import (
    ErrorKind,
    ExecutionError,
    ExecutionLimits,
    SafeExecutor,
    normalize_error,
)
from quarry_api.sql.validator import Verdict, validate_sql

LIMITS = ExecutionLimits()


def test_rejected_verdict_is_never_executed() -> None:
    verdict = validate_sql("DELETE FROM orders")
    assert not verdict.ok
    executor = SafeExecutor("host=localhost port=1")
    with pytest.raises(ValueError, match="did not pass validation"):
        executor.execute(verdict)
    with pytest.raises(ValueError):
        executor.explain(Verdict(ok=True, reason="ok", sql=None))


@pytest.mark.parametrize("field", ["statement_timeout_ms", "max_rows", "max_result_bytes"])
def test_limits_must_be_positive(field: str) -> None:
    with pytest.raises(ValueError):
        ExecutionLimits(**{field: 0})


def test_unreachable_db_is_not_repairable() -> None:
    info = conninfo.make_conninfo(host="127.0.0.1", port=1, connect_timeout=1)
    with pytest.raises(ExecutionError) as caught:
        SafeExecutor(info).execute(Verdict(ok=True, reason="ok", sql="SELECT 1"))
    assert caught.value.kind is ErrorKind.UNAVAILABLE
    assert not caught.value.repairable
    assert caught.value.message == "The analytics database is unavailable."


def test_timeout_message_uses_the_limit() -> None:
    error = normalize_error(errors.QueryCanceled("canceling statement"), ExecutionLimits(1234))
    assert error.kind is ErrorKind.TIMEOUT and "1234 ms" in error.message


def test_unknown_sqlstate_class_falls_back_to_other() -> None:
    error = normalize_error(errors.AdminShutdown("terminating connection"), LIMITS)
    assert error.kind is ErrorKind.OTHER and error.sqlstate == "57P01"


def test_long_multiline_messages_are_truncated_to_one_line() -> None:
    error = normalize_error(errors.DivisionByZero("x" * 500 + "\nDETAIL: secret"), LIMITS)
    assert error.kind is ErrorKind.DATA
    assert "\n" not in error.message and len(error.message) < 250
