"""The analytics data source (demo DB or bring-your-own Postgres) and its read-only check.

Usage (from apps/api): ``uv run python -m quarry_api.analytics.datasource`` prints the report and
exits non-zero when the configured role is not safe to give to the agent.

The check reads only role attributes and privilege functions (``has_*_privilege``, ``pg_has_role``)
as the agent's own login: nothing is written, not even a probe row. Failures block the agent (fail
closed); warnings are shown to users. Whatever the source, the agent goes through the same layers:
sqlglot validation with the allow-list, the EXPLAIN cost gate and the read-only executor.
"""

import asyncio
import logging
import sys
from dataclasses import dataclass, field
from typing import Literal

import psycopg
from psycopg.rows import TupleRow

from quarry_api.analytics.seed import ALLOWED_TABLES
from quarry_api.config import Settings, get_settings
from quarry_api.logging_config import configure_logging

logger = logging.getLogger(__name__)

_ROLE_SQL = """
SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls
FROM pg_roles WHERE rolname = current_user
"""

# Predefined roles that grant writes, file access or program execution (absent ones are skipped).
_POWERFUL_ROLES_SQL = """
SELECT rolname FROM pg_roles
WHERE rolname = ANY(%s) AND pg_has_role(current_user, oid, 'MEMBER')
ORDER BY rolname
"""
_POWERFUL_ROLES = [
    "pg_write_all_data",
    "pg_read_server_files",
    "pg_write_server_files",
    "pg_execute_server_program",
    "pg_signal_backend",
]

_DATABASE_SQL = """
SELECT has_database_privilege(current_database(), 'CREATE'),
       has_database_privilege(current_database(), 'TEMP'),
       current_setting('default_transaction_read_only'),
       current_setting('statement_timeout')
"""

# Any write-capable privilege on any relation outside the system schemas.
_WRITABLE_TABLES_SQL = """
SELECT n.nspname || '.' || c.relname
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
  AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg_toast%'
  AND (has_table_privilege(c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER')
       OR has_any_column_privilege(c.oid, 'INSERT, UPDATE, REFERENCES'))
ORDER BY 1 LIMIT 10
"""

# UPDATE or USAGE on a sequence allows nextval()/setval(), which change it.
_WRITABLE_SEQUENCES_SQL = """
SELECT n.nspname || '.' || c.relname
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'S' AND n.nspname NOT IN ('pg_catalog', 'information_schema')
  AND CASE WHEN c.relkind = 'S' THEN has_sequence_privilege(c.oid, 'UPDATE, USAGE') END
ORDER BY 1 LIMIT 10
"""

_CREATE_SCHEMAS_SQL = """
SELECT nspname FROM pg_namespace
WHERE nspname NOT IN ('pg_catalog', 'information_schema') AND nspname NOT LIKE 'pg_toast%'
  AND nspname NOT LIKE 'pg_temp%' AND has_schema_privilege(oid, 'CREATE')
ORDER BY 1
"""

# Allow-listed tables the role can SELECT (the validator only accepts unqualified public tables).
_READABLE_SQL = """
SELECT c.relname
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm') AND c.relname = ANY(%s)
  AND has_table_privilege(c.oid, 'SELECT')
"""

# Shown for every external source: the safety layer limits the agent, not what it reveals.
EXTERNAL_WARNINGS = (
    "External database: questions run as live queries against it. Prefer a read replica.",
    "Schema metadata, low-cardinality text values and result rows are sent to the configured "
    "LLM provider. Allow-list only tables you are allowed to share.",
)


class UnsafeDataSource(Exception):
    """The analytics role failed the read-only check; the agent must not use it."""


@dataclass(frozen=True)
class ReadOnlyReport:
    failures: tuple[str, ...]
    warnings: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.failures


@dataclass(frozen=True)
class DataSourceInfo:
    kind: Literal["demo", "external"]
    database: str
    allowed_tables: tuple[str, ...]
    report: ReadOnlyReport
    warnings: tuple[str, ...] = field(default=())


def allowed_tables(settings: Settings) -> tuple[str, ...]:
    """The tables the agent may query: the demo allow-list or the explicit external one."""
    if settings.analytics_source == "external":
        return settings.external_allowed_tables
    return ALLOWED_TABLES


def check_read_only(conn: psycopg.Connection[TupleRow], tables: tuple[str, ...]) -> ReadOnlyReport:
    """Inspect the connected role's attributes and privileges; nothing is written."""
    failures: list[str] = []
    warnings: list[str] = []
    with conn.cursor() as cur:
        cur.execute(_ROLE_SQL)
        row = cur.fetchone()
        if row is None:
            return ReadOnlyReport(("The current role was not found in pg_roles.",), ())
        attributes = ("SUPERUSER", "CREATEDB", "CREATEROLE", "REPLICATION", "BYPASSRLS")
        granted = [name for name, value in zip(attributes, row, strict=True) if value]
        if granted:
            failures.append(f"Role has privileged attributes: {', '.join(granted)}.")

        cur.execute(_POWERFUL_ROLES_SQL, (_POWERFUL_ROLES,))
        if members := [r[0] for r in cur.fetchall()]:
            failures.append(f"Role is a member of {', '.join(members)}.")

        cur.execute(_DATABASE_SQL)
        create_db, temp, default_read_only, timeout = cur.fetchone() or (True, True, "off", "0")
        if create_db:
            failures.append("Role can CREATE schemas in the database.")
        if temp:
            warnings.append("Role can create temporary tables (REVOKE TEMP ... FROM PUBLIC).")
        if default_read_only != "on":
            warnings.append("default_transaction_read_only is off for the role.")
        if timeout in ("0", "0ms"):
            warnings.append("The role has no statement_timeout.")

        cur.execute(_CREATE_SCHEMAS_SQL)
        if schemas := [r[0] for r in cur.fetchall()]:
            failures.append(f"Role can CREATE objects in schemas: {', '.join(schemas)}.")

        cur.execute(_WRITABLE_TABLES_SQL)
        if writable := [r[0] for r in cur.fetchall()]:
            failures.append(f"Role has write privileges on: {', '.join(writable)}.")

        cur.execute(_WRITABLE_SEQUENCES_SQL)
        if sequences := [r[0] for r in cur.fetchall()]:
            failures.append(f"Role can advance or set sequences: {', '.join(sequences)}.")

        cur.execute(_READABLE_SQL, (list(tables),))
        readable = {r[0] for r in cur.fetchall()}
        if missing := [t for t in tables if t not in readable]:
            failures.append(f"Allow-listed tables not found or not readable: {', '.join(missing)}.")
    return ReadOnlyReport(tuple(failures), tuple(warnings))


def inspect_datasource(settings: Settings) -> DataSourceInfo:
    """Connect as the agent's read-only role and describe the source (blocking)."""
    tables = allowed_tables(settings)
    with psycopg.connect(settings.analytics_conninfo()) as conn:
        report = check_read_only(conn, tables)
        conn.rollback()  # only reads happened; end the transaction without committing anything
    extra = EXTERNAL_WARNINGS if settings.analytics_source == "external" else ()
    return DataSourceInfo(
        kind=settings.analytics_source,
        database=settings.analytics_db_name,
        allowed_tables=tables,
        report=report,
        warnings=extra + report.warnings,
    )


def ensure_read_only(info: DataSourceInfo) -> None:
    """Fail closed: the agent never runs on a role that failed the check."""
    if not info.report.ok:
        raise UnsafeDataSource("; ".join(info.report.failures))


async def inspect_datasource_async(settings: Settings) -> DataSourceInfo:
    return await asyncio.to_thread(inspect_datasource, settings)


def main() -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    info = inspect_datasource(settings)
    print(f"Source: {info.kind} ({info.database}); tables: {', '.join(info.allowed_tables)}")
    for warning in info.warnings:
        print(f"WARNING: {warning}")
    for failure in info.report.failures:
        print(f"FAIL: {failure}")
    print("Read-only check: " + ("passed" if info.report.ok else "FAILED"))
    return 0 if info.report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
