"""Introspect the analytics DB (allow-listed tables only) into a plain snapshot.

Uses sync psycopg with the agent's read-only role: least privilege, and psycopg async does not run
on Windows' Proactor event loop. Callers in async code wrap it in ``asyncio.to_thread``.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field

import psycopg
from psycopg import sql
from psycopg.rows import TupleRow

# Sample values are only kept for low-cardinality text columns (status, channel, ...). This keeps
# free text and PII (names, emails) out of the catalog and out of LLM prompts.
SAMPLE_LIMIT = 20
SAMPLE_MAX_CHARS = 64

_TABLES_SQL = """
SELECT c.relname, obj_description(c.oid, 'pg_class')
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm') AND c.relname = ANY(%s)
ORDER BY c.relname
"""

_COLUMNS_SQL = """
SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull,
       COALESCE(a.attnum = ANY(pk.conkey), false), col_description(c.oid, a.attnum),
       t.typcategory = 'S'
FROM pg_attribute a
JOIN pg_class c ON c.oid = a.attrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_type t ON t.oid = a.atttypid
LEFT JOIN pg_constraint pk ON pk.conrelid = c.oid AND pk.contype = 'p'
WHERE n.nspname = 'public' AND c.relname = ANY(%s) AND a.attnum > 0 AND NOT a.attisdropped
ORDER BY c.relname, a.attnum
"""

# Both ends must be allow-listed, so a FK from a hidden table never reveals its name.
_FOREIGN_KEYS_SQL = """
SELECT con.conname, src.relname, tgt.relname,
       ARRAY(SELECT a.attname FROM unnest(con.conkey) WITH ORDINALITY k(num, ord)
             JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.num ORDER BY k.ord),
       ARRAY(SELECT a.attname FROM unnest(con.confkey) WITH ORDINALITY k(num, ord)
             JOIN pg_attribute a ON a.attrelid = con.confrelid AND a.attnum = k.num ORDER BY k.ord)
FROM pg_constraint con
JOIN pg_class src ON src.oid = con.conrelid
JOIN pg_class tgt ON tgt.oid = con.confrelid
JOIN pg_namespace n ON n.oid = src.relnamespace
WHERE con.contype = 'f' AND n.nspname = 'public'
  AND src.relname = ANY(%s) AND tgt.relname = ANY(%s)
ORDER BY src.relname, con.conname
"""


@dataclass(frozen=True)
class ColumnInfo:
    name: str
    data_type: str
    is_nullable: bool
    is_primary_key: bool
    description: str | None
    sample_values: tuple[str, ...] = ()


@dataclass(frozen=True)
class ForeignKeyInfo:
    name: str
    source_table: str
    source_columns: tuple[str, ...]
    target_table: str
    target_columns: tuple[str, ...]


@dataclass(frozen=True)
class TableInfo:
    name: str
    description: str | None
    columns: tuple[ColumnInfo, ...]
    foreign_keys: tuple[ForeignKeyInfo, ...] = field(default=())


def pick_samples(values: Sequence[str], limit: int = SAMPLE_LIMIT) -> tuple[str, ...]:
    """Keep all distinct values of a categorical column, or none if it has more than `limit`."""
    if len(values) > limit:
        return ()
    return tuple(value[:SAMPLE_MAX_CHARS] for value in values)


def _sample_values(cur: psycopg.Cursor[TupleRow], table: str, column: str) -> tuple[str, ...]:
    ident = sql.Identifier(column)
    query = sql.SQL(
        "SELECT DISTINCT {col}::text FROM {table} WHERE {col} IS NOT NULL ORDER BY 1 LIMIT {n}"
    ).format(col=ident, table=sql.Identifier(table), n=sql.Literal(SAMPLE_LIMIT + 1))
    cur.execute(query)
    return pick_samples([row[0] for row in cur.fetchall()])


def introspect(
    conn: psycopg.Connection[TupleRow], allowed_tables: Sequence[str]
) -> list[TableInfo]:
    """Read tables, columns, primary/foreign keys, comments and sample values."""
    allowed = list(allowed_tables)
    with conn.cursor() as cur:
        cur.execute(_TABLES_SQL, (allowed,))
        descriptions: dict[str, str | None] = {name: desc for name, desc in cur.fetchall()}

        columns: dict[str, list[ColumnInfo]] = {name: [] for name in descriptions}
        cur.execute(_COLUMNS_SQL, (allowed,))
        for table, name, data_type, nullable, is_pk, desc, is_text in cur.fetchall():
            samples = _sample_values(cur, table, name) if is_text and not is_pk else ()
            columns[table].append(ColumnInfo(name, data_type, nullable, is_pk, desc, samples))

        foreign_keys: dict[str, list[ForeignKeyInfo]] = {name: [] for name in descriptions}
        cur.execute(_FOREIGN_KEYS_SQL, (allowed, allowed))
        for name, source, target, source_cols, target_cols in cur.fetchall():
            foreign_keys[source].append(
                ForeignKeyInfo(name, source, tuple(source_cols), target, tuple(target_cols))
            )

    return [
        TableInfo(name, desc, tuple(columns[name]), tuple(foreign_keys[name]))
        for name, desc in descriptions.items()
    ]
