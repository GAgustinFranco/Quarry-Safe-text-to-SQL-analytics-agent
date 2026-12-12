"""Safe, read-only execution of validated SQL against the analytics DB.

Only a passing `Verdict` from the validator is accepted, and its regenerated `sql` is what runs.
Every query gets its own short transaction with layered limits:

- the agent's read-only login role (no write grants, `default_transaction_read_only`);
- `SET TRANSACTION READ ONLY` plus a per-query `statement_timeout` (SET LOCAL semantics);
- the extended query protocol (`cursor.stream`), so the server rejects stacked statements;
- rows are streamed and capped by count and by serialized size; the query is cancelled once a
  cap is hit instead of pulling the whole result into memory.

DB errors become an `ExecutionError` with a stable `kind` and a short, LLM-friendly message for
the repair loop. Messages keep only the server's primary line (truncated), never details that may
echo data values. Sync psycopg on purpose: async psycopg does not run on Windows' Proactor loop,
so the async wrappers use `asyncio.to_thread`.
"""

import asyncio
import json
import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import psycopg

from quarry_api.config import Settings
from quarry_api.sql.validator import Verdict

_MAX_MESSAGE_CHARS = 160


@dataclass(frozen=True, slots=True)
class ExecutionLimits:
    statement_timeout_ms: int = 5_000
    max_rows: int = 1_000
    max_result_bytes: int = 1_000_000

    def __post_init__(self) -> None:
        if min(self.statement_timeout_ms, self.max_rows, self.max_result_bytes) < 1:
            raise ValueError("execution limits must be >= 1")


class Truncation(StrEnum):
    ROW_LIMIT = "row_limit"
    SIZE_LIMIT = "size_limit"


@dataclass(frozen=True, slots=True)
class QueryResult:
    columns: tuple[str, ...]
    rows: list[tuple[Any, ...]]
    truncated: Truncation | None
    elapsed_ms: float

    def __post_init__(self) -> None:
        # Checkpoint serializers round-trip tuples as lists; keep the declared types.
        object.__setattr__(self, "columns", tuple(self.columns))
        object.__setattr__(self, "rows", [tuple(row) for row in self.rows])

    @property
    def row_count(self) -> int:
        return len(self.rows)


@dataclass(frozen=True, slots=True)
class CostEstimate:
    """Planner estimate from EXPLAIN (FORMAT JSON); the query itself is not run."""

    total_cost: float
    startup_cost: float
    plan_rows: int
    node_type: str


class ErrorKind(StrEnum):
    TIMEOUT = "timeout"
    READ_ONLY = "read_only"
    PERMISSION = "permission"
    UNDEFINED_TABLE = "undefined_table"
    UNDEFINED_COLUMN = "undefined_column"
    UNDEFINED_FUNCTION = "undefined_function"
    AMBIGUOUS_COLUMN = "ambiguous_column"
    SYNTAX = "syntax"
    INVALID_QUERY = "invalid_query"
    DATA = "data"
    RESOURCES = "resources"
    UNAVAILABLE = "unavailable"
    OTHER = "other"


class ExecutionError(Exception):
    """A failed query, normalized. `repairable` tells the repair loop whether a rewrite may help."""

    def __init__(
        self, kind: ErrorKind, message: str, *, sqlstate: str | None, repairable: bool
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.sqlstate = sqlstate
        self.repairable = repairable


class SafeExecutor:
    def __init__(self, conninfo: str, limits: ExecutionLimits | None = None) -> None:
        self._conninfo = conninfo
        self.limits = limits or ExecutionLimits()

    @classmethod
    def from_settings(cls, settings: Settings) -> "SafeExecutor":
        """Executor on the read-only role with limits from settings."""
        return cls(
            settings.analytics_conninfo(),
            ExecutionLimits(
                statement_timeout_ms=settings.query_timeout_ms,
                max_rows=settings.query_max_rows,
                max_result_bytes=settings.query_max_result_bytes,
            ),
        )

    def execute(self, verdict: Verdict) -> QueryResult:
        query = _validated_sql(verdict)
        started = time.perf_counter()
        rows: list[tuple[Any, ...]] = []
        truncated: Truncation | None = None
        size = 0
        try:
            with self._transaction() as conn, conn.cursor() as cur:
                # Leaving the stream early cancels the query server-side.
                for row in cur.stream(query):
                    if len(rows) >= self.limits.max_rows:
                        truncated = Truncation.ROW_LIMIT
                        break
                    size += len(json.dumps(row, default=str))
                    if size > self.limits.max_result_bytes:
                        truncated = Truncation.SIZE_LIMIT
                        break
                    rows.append(row)
                columns = tuple(col.name for col in cur.description or ())
        except psycopg.Error as exc:
            raise normalize_error(exc, self.limits) from exc
        elapsed_ms = (time.perf_counter() - started) * 1000
        return QueryResult(columns, rows, truncated, round(elapsed_ms, 1))

    def explain(self, verdict: Verdict) -> CostEstimate:
        query = b"EXPLAIN (FORMAT JSON) " + _validated_sql(verdict)
        try:
            with self._transaction() as conn, conn.cursor() as cur:
                result = next(iter(cur.stream(query)))[0]
        except psycopg.Error as exc:
            raise normalize_error(exc, self.limits) from exc
        plan = result[0]["Plan"]
        return CostEstimate(
            total_cost=float(plan["Total Cost"]),
            startup_cost=float(plan["Startup Cost"]),
            plan_rows=int(plan["Plan Rows"]),
            node_type=str(plan["Node Type"]),
        )

    async def execute_async(self, verdict: Verdict) -> QueryResult:
        return await asyncio.to_thread(self.execute, verdict)

    async def explain_async(self, verdict: Verdict) -> CostEstimate:
        return await asyncio.to_thread(self.explain, verdict)

    def _transaction(self) -> psycopg.Connection[tuple[Any, ...]]:
        """Fresh connection whose open transaction is read-only with a local timeout.

        The caller's `with` block ends the transaction and closes the connection; there is
        nothing to commit, since a read-only transaction cannot change data.
        """
        conn = psycopg.connect(self._conninfo)
        try:
            conn.execute("SET TRANSACTION READ ONLY")
            conn.execute(
                "SELECT set_config('statement_timeout', %s, true)",
                (str(self.limits.statement_timeout_ms),),
            )
        except BaseException:
            conn.close()
            raise
        return conn


def _validated_sql(verdict: Verdict) -> bytes:
    if not verdict.ok or verdict.sql is None:
        raise ValueError("refusing to execute SQL that did not pass validation")
    return verdict.sql.encode()  # bytes: generated SQL is not a LiteralString


# (kind, repairable, message template). {msg} is the server's primary message, truncated.
_BY_SQLSTATE: dict[str, tuple[ErrorKind, bool, str]] = {
    "57014": (ErrorKind.TIMEOUT, True, ""),  # message built from the limit, see below
    "25006": (ErrorKind.READ_ONLY, True, "Only read-only SELECT queries are allowed."),
    "42501": (
        ErrorKind.PERMISSION,
        True,
        "Permission denied ({msg}). Use only the allowed tables and functions.",
    ),
    "42P01": (ErrorKind.UNDEFINED_TABLE, True, "{msg}. Use only tables from the given schema."),
    "42703": (ErrorKind.UNDEFINED_COLUMN, True, "{msg}. Check column names and table aliases."),
    "42883": (
        ErrorKind.UNDEFINED_FUNCTION,
        True,
        "{msg}. Check the function name and argument types; add explicit casts.",
    ),
    "42702": (ErrorKind.AMBIGUOUS_COLUMN, True, "{msg}. Qualify the column with its table alias."),
    "42601": (ErrorKind.SYNTAX, True, "Syntax error: {msg}."),
}
_BY_CLASS: dict[str, tuple[ErrorKind, bool, str]] = {
    "42": (ErrorKind.INVALID_QUERY, True, "Invalid query: {msg}."),
    "22": (ErrorKind.DATA, True, "Data error: {msg}. Guard with casts, NULLIF or filters."),
    "53": (
        ErrorKind.RESOURCES,
        True,
        "The query needs too many resources. Aggregate or filter more.",
    ),
    "54": (ErrorKind.RESOURCES, True, "The query is too complex. Simplify it."),
    "08": (ErrorKind.UNAVAILABLE, False, "The analytics database is unavailable."),
}


def normalize_error(exc: psycopg.Error, limits: ExecutionLimits) -> ExecutionError:
    """Map a psycopg error to a short, stable message (no SQL, no data-bearing details)."""
    sqlstate = exc.sqlstate
    primary = _short(exc.diag.message_primary or str(exc))
    if sqlstate is None:
        # Client-side failure (connection refused, dropped socket): no server error code.
        if isinstance(exc, psycopg.OperationalError):
            kind, repairable, template = _BY_CLASS["08"]
        else:
            kind, repairable, template = ErrorKind.OTHER, False, "Database error: {msg}."
    elif sqlstate == "57014":
        return ExecutionError(
            ErrorKind.TIMEOUT,
            f"The query exceeded the {limits.statement_timeout_ms} ms time limit and was "
            "cancelled. Filter earlier, aggregate, or avoid large joins.",
            sqlstate=sqlstate,
            repairable=True,
        )
    else:
        kind, repairable, template = _BY_SQLSTATE.get(sqlstate) or _BY_CLASS.get(
            sqlstate[:2], (ErrorKind.OTHER, True, "Database error: {msg}.")
        )
    message = template.format(msg=primary.rstrip("."))
    return ExecutionError(kind, message, sqlstate=sqlstate, repairable=repairable)


def _short(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= _MAX_MESSAGE_CHARS else line[: _MAX_MESSAGE_CHARS - 3] + "..."
