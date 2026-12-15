"""Seed the analytics DB and (re)create the agent's read-only role.

Usage (from apps/api, analytics DB up): ``uv run python -m quarry_api.analytics.seed``

Drops and recreates the demo schema in one transaction, loads deterministic data with COPY and
applies least-privilege grants. Running it again yields identical data. Uses sync psycopg on
purpose: it is a one-shot CLI, and psycopg async does not run on Windows' Proactor event loop.
"""

from importlib.resources import files
from typing import LiteralString

import psycopg
from psycopg import sql
from psycopg.rows import TupleRow

from quarry_api.analytics.generate import COLUMNS, Dataset, generate
from quarry_api.config import Settings, get_settings

# The only objects the agent may read. Everything else (payment_tokens, internal.*) stays hidden.
ALLOWED_TABLES = (
    "categories",
    "products",
    "customers",
    "orders",
    "order_items",
    "payments",
    "shipments",
)
READONLY_STATEMENT_TIMEOUT = "15s"
READONLY_CONNECTION_LIMIT = 10


def _table(name: str) -> sql.Identifier:
    return sql.Identifier(*name.split("."))


def load_data(cur: psycopg.Cursor[TupleRow], data: Dataset) -> None:
    for name, rows in data.tables.items():
        stmt = sql.SQL("COPY {} ({}) FROM STDIN").format(
            _table(name), sql.SQL(", ").join(map(sql.Identifier, COLUMNS[name]))
        )
        with cur.copy(stmt) as copy:
            for row in rows:
                copy.write_row(row)


# pg_roles flag -> clause that turns it off. The role must end up with all of them off.
REVOKED_ATTRIBUTES: dict[str, LiteralString] = {
    "rolsuper": "NOSUPERUSER",
    "rolcreatedb": "NOCREATEDB",
    "rolcreaterole": "NOCREATEROLE",
    "rolinherit": "NOINHERIT",
    "rolreplication": "NOREPLICATION",
    "rolbypassrls": "NOBYPASSRLS",
}


def revoked_attribute_clauses(current: dict[str, bool]) -> list[LiteralString]:
    """`NO...` clauses for the attributes the role holds now (an empty list when none).

    PostgreSQL 16+ refuses even a no-op `NOSUPERUSER`/`NOREPLICATION`/`NOBYPASSRLS` from an admin
    without that attribute (managed Postgres such as Neon). Skipping a clause for an attribute that
    is already off changes nothing; one that is on is still revoked, or the seed fails.
    """
    return [clause for flag, clause in REVOKED_ATTRIBUTES.items() if current[flag]]


def apply_readonly_role(cur: psycopg.Cursor[TupleRow], settings: Settings) -> None:
    """Create/refresh the read-only login role and grant SELECT on the allow-list only."""
    role = sql.Identifier(settings.analytics_db_readonly_user)
    db = sql.Identifier(settings.analytics_db_name)
    password = settings.analytics_db_readonly_password.get_secret_value()

    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (settings.analytics_db_readonly_user,))
    if cur.fetchone() is None:
        cur.execute(sql.SQL("CREATE ROLE {}").format(role))
    cur.execute(
        sql.SQL("SELECT {} FROM pg_roles WHERE rolname = %s").format(
            sql.SQL(", ").join(map(sql.Identifier, REVOKED_ATTRIBUTES))
        ),
        (settings.analytics_db_readonly_user,),
    )
    current = cur.fetchone()
    if current is None:
        raise RuntimeError(f"role {settings.analytics_db_readonly_user} vanished during the seed")
    revoke = revoked_attribute_clauses(dict(zip(REVOKED_ATTRIBUTES, current, strict=True)))
    statements: list[sql.Composed | sql.SQL] = [
        sql.SQL("ALTER ROLE {} WITH LOGIN {} CONNECTION LIMIT {} PASSWORD {}").format(
            role,
            sql.SQL(" ").join(map(sql.SQL, revoke)),
            sql.Literal(READONLY_CONNECTION_LIMIT),
            sql.Literal(password),
        ),
        # Defense in depth: even a granted write would fail inside a read-only transaction.
        sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(role),
        sql.SQL("ALTER ROLE {} SET statement_timeout = {}").format(
            role, sql.Literal(READONLY_STATEMENT_TIMEOUT)
        ),
        sql.SQL("ALTER ROLE {} SET search_path = public").format(role),
        # PUBLIC gets CONNECT/TEMP on databases and USAGE on schema public by default: remove it.
        sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(db),
        sql.SQL("REVOKE ALL ON SCHEMA public FROM PUBLIC"),
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(db, role),
        sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role),
        sql.SQL("GRANT SELECT ON {} TO {}").format(
            sql.SQL(", ").join(map(_table, ALLOWED_TABLES)), role
        ),
    ]
    for stmt in statements:
        cur.execute(stmt)


def seed(settings: Settings) -> Dataset:
    data = generate()
    schema_sql = files("quarry_api.analytics").joinpath("schema.sql").read_text(encoding="utf-8")
    with (
        psycopg.connect(settings.analytics_conninfo(admin=True)) as conn,
        conn.cursor() as cur,
    ):
        cur.execute(schema_sql.encode())  # bytes: a file is not a LiteralString
        load_data(cur, data)
        apply_readonly_role(cur, settings)
        cur.execute("ANALYZE")
    return data  # the connection context manager committed the single transaction


def main() -> None:
    settings = get_settings()
    data = seed(settings)
    print(f"Seeded {settings.analytics_db_name} on port {settings.analytics_db_port}:")
    for name, count in data.counts().items():
        print(f"  {name:<20} {count:>7,}")
    print(f"Fingerprint: {data.fingerprint()}")


if __name__ == "__main__":
    main()
