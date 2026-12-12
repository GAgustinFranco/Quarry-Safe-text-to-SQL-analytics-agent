"""sqlglot-based validator for untrusted (LLM-generated) SQL against the analytics DB.

The input is parsed with the PostgreSQL dialect and checked against an allow-list policy:
exactly one read-only SELECT (CTEs allowed, never data-modifying), only allow-listed tables,
no system catalogs, no unknown or dangerous functions, no comments. On success the verdict
carries SQL *regenerated from the AST* with an enforced LIMIT: what was validated is exactly
what gets executed, so whitespace, casing and quoting tricks in the raw text cannot survive.

This is one layer of defense in depth; the read-only role and transaction (T06) are the hard
boundary. See docs/ANALYTICS_DB.md for the role.
"""

import re
from collections.abc import Collection
from dataclasses import dataclass
from enum import StrEnum

from sqlglot import exp
from sqlglot.dialects.postgres import Postgres
from sqlglot.errors import SqlglotError

from quarry_api.analytics.seed import ALLOWED_TABLES

DEFAULT_MAX_ROWS = 1000
MAX_SQL_CHARS = 20_000

_DIALECT = Postgres()
# Control characters other than tab/newline/carriage return (NUL truncation, terminal tricks).
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SYSTEM_SCHEMAS = frozenset({"pg_catalog", "information_schema", "pg_toast"})

# Any node of these types makes the query unacceptable, wherever it appears (incl. inside CTEs).
_DATA_MODIFYING: tuple[type[exp.Expr], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.TruncateTable,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.Copy,
    exp.Into,  # SELECT ... INTO new_table
)
_FORBIDDEN: tuple[type[exp.Expr], ...] = (
    exp.Command,  # anything sqlglot could not parse (EXPLAIN, SHOW, DO, LISTEN, ...)
    exp.Lock,  # SELECT ... FOR UPDATE/SHARE takes row locks
    exp.Set,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Grant,
    exp.Revoke,
    exp.Analyze,
    exp.Pragma,
    exp.Use,
    exp.Kill,
    exp.Describe,
    exp.Show,
    exp.Declare,
    exp.Values,
)
# Typed sqlglot nodes that only reveal server/session details.
_FORBIDDEN_FUNCTIONS: tuple[type[exp.Expr], ...] = (
    exp.CurrentUser,
    exp.SessionUser,
    exp.CurrentDatabase,
    exp.CurrentSchema,
    exp.CurrentVersion,
)

# Functions sqlglot does not model (exp.Anonymous) must be on this list. Known ones (COUNT,
# DATE_TRUNC, COALESCE, ...) parse into typed nodes and are allowed unless denied above.
_ALLOWED_UNKNOWN_FUNCTIONS = frozenset(
    {
        "abs", "age", "array_agg", "bool_and", "bool_or", "btrim", "cbrt", "ceil", "ceiling",
        "char_length", "character_length", "concat_ws", "corr", "covar_pop", "covar_samp",
        "cume_dist", "date_bin", "degrees", "dense_rank", "div", "first_value", "floor",
        "format", "initcap", "isfinite", "justify_days", "justify_hours", "lag", "last_value",
        "lead", "left", "length", "ln", "log", "lpad", "ltrim", "make_interval",
        "make_timestamp", "mod", "mode", "nth_value", "ntile", "num_nonnulls", "num_nulls",
        "percent_rank", "power", "radians", "rank", "regexp_match", "regexp_replace",
        "repeat", "replace", "reverse", "right", "row_number", "rpad", "rtrim", "sign",
        "sqrt", "stddev", "stddev_pop", "stddev_samp", "strpos", "substr", "to_number",
        "to_timestamp", "translate", "trunc", "var_pop", "var_samp", "variance",
        "width_bucket",
    }
)  # fmt: skip
# Explicitly dangerous names/prefixes get a clearer reason than "not on the allow-list".
_DANGEROUS_FUNCTION_PREFIXES = ("pg_", "lo_", "dblink", "txid_", "inet_")
_DANGEROUS_FUNCTIONS = frozenset(
    {
        "set_config", "current_setting", "copy", "query_to_xml", "query_to_xml_and_xmlschema",
        "table_to_xml", "database_to_xml", "schema_to_xml", "nextval", "setval", "currval",
        "lastval", "version", "has_table_privilege", "to_regclass",
    }
)  # fmt: skip


class Violation(StrEnum):
    """Why a query was rejected (stable codes for the audit log and the repair loop)."""

    EMPTY = "empty"
    TOO_LONG = "too_long"
    INVALID_CHARACTERS = "invalid_characters"
    COMMENT = "comment"
    PARSE_ERROR = "parse_error"
    MULTIPLE_STATEMENTS = "multiple_statements"
    NOT_SELECT = "not_select"
    DATA_MODIFYING = "data_modifying"
    FORBIDDEN_CONSTRUCT = "forbidden_construct"
    SYSTEM_CATALOG = "system_catalog"
    TABLE_NOT_ALLOWED = "table_not_allowed"
    FUNCTION_NOT_ALLOWED = "function_not_allowed"


@dataclass(frozen=True, slots=True)
class Verdict:
    """Validator outcome. `sql` (normalized, LIMIT enforced) is set only when `ok` is True."""

    ok: bool
    reason: str
    violation: Violation | None = None
    sql: str | None = None
    tables: tuple[str, ...] = ()
    limit: int | None = None

    def __post_init__(self) -> None:
        # Checkpoint serializers round-trip tuples as lists; keep the declared type.
        object.__setattr__(self, "tables", tuple(self.tables))


class _Rejected(Exception):
    def __init__(self, violation: Violation, reason: str) -> None:
        super().__init__(reason)
        self.violation = violation
        self.reason = reason


def validate_sql(
    sql: str,
    *,
    allowed_tables: Collection[str] = ALLOWED_TABLES,
    max_rows: int = DEFAULT_MAX_ROWS,
) -> Verdict:
    """Validate one untrusted SQL string. Never raises for bad input; returns a Verdict."""
    if max_rows < 1:
        raise ValueError("max_rows must be >= 1")
    try:
        return _validate(sql, frozenset(t.lower() for t in allowed_tables), max_rows)
    except _Rejected as rejected:
        return Verdict(ok=False, reason=rejected.reason, violation=rejected.violation)


def _validate(sql: str, allowed: frozenset[str], max_rows: int) -> Verdict:
    if not sql.strip():
        raise _Rejected(Violation.EMPTY, "The query is empty.")
    if len(sql) > MAX_SQL_CHARS:
        raise _Rejected(Violation.TOO_LONG, f"The query exceeds {MAX_SQL_CHARS} characters.")
    if _CONTROL_CHARS.search(sql):
        raise _Rejected(Violation.INVALID_CHARACTERS, "The query contains control characters.")

    tree = _parse_single(sql)
    _check_statement_type(tree)
    for node in tree.walk():
        _check_node(node)
    tables = _check_tables(tree, allowed)
    limit = _enforce_limit(tree, max_rows)
    return Verdict(
        ok=True,
        reason="ok",
        sql=tree.sql(dialect=_DIALECT),
        tables=tables,
        limit=limit,
    )


def _parse_single(sql: str) -> exp.Expr:
    try:
        tokens = _DIALECT.tokenize(sql)
        # Comments are never needed in generated SQL and are a classic smuggling vector.
        if any(token.comments for token in tokens):
            raise _Rejected(Violation.COMMENT, "SQL comments are not allowed.")
        statements = [s for s in _DIALECT.parser().parse(tokens, sql) if s is not None]
    except SqlglotError as err:
        raise _Rejected(Violation.PARSE_ERROR, f"Invalid SQL: {_short(str(err))}") from err
    except RecursionError as err:
        raise _Rejected(Violation.PARSE_ERROR, "The query is nested too deeply.") from err
    if not statements:
        raise _Rejected(Violation.EMPTY, "The query is empty.")
    if len(statements) > 1:
        raise _Rejected(
            Violation.MULTIPLE_STATEMENTS, "Only one statement is allowed (no ';' chaining)."
        )
    return statements[0]


def _check_statement_type(tree: exp.Expr) -> None:
    inner = tree.unnest() if isinstance(tree, exp.Subquery) else tree
    if isinstance(inner, exp.Select | exp.SetOperation):
        return
    if isinstance(inner, _DATA_MODIFYING):
        raise _Rejected(Violation.DATA_MODIFYING, "Only read-only SELECT queries are allowed.")
    raise _Rejected(Violation.NOT_SELECT, "Only SELECT queries (optionally with CTEs) are allowed.")


def _check_node(node: exp.Expr) -> None:
    if isinstance(node, _DATA_MODIFYING):
        raise _Rejected(
            Violation.DATA_MODIFYING,
            f"Data-modifying statements are not allowed (found {node.key.upper()}).",
        )
    if isinstance(node, _FORBIDDEN):
        raise _Rejected(
            Violation.FORBIDDEN_CONSTRUCT, f"{node.key.upper()} is not allowed in queries."
        )
    if isinstance(node, exp.Identifier) and node.name.lower() in _SYSTEM_SCHEMAS:
        raise _Rejected(Violation.SYSTEM_CATALOG, "System catalogs are not accessible.")
    if isinstance(node, exp.DataType) and node.sql(dialect=_DIALECT).lower().startswith("reg"):
        # 'pg_authid'::regclass and friends resolve catalog objects by name.
        raise _Rejected(Violation.SYSTEM_CATALOG, "Casts to reg* catalog types are not allowed.")
    if isinstance(node, exp.Func):
        _check_function(node)


def _check_function(func: exp.Func) -> None:
    if isinstance(func.parent, exp.Dot):
        raise _Rejected(
            Violation.FUNCTION_NOT_ALLOWED, "Schema-qualified function calls are not allowed."
        )
    if isinstance(func, _FORBIDDEN_FUNCTIONS):
        raise _Rejected(
            Violation.FUNCTION_NOT_ALLOWED,
            f"Function {func.sql_name()} is not allowed (server introspection).",
        )
    if not isinstance(func, exp.Anonymous):
        return
    name = func.name.lower()
    shown = _short(name, 64)
    if name in _DANGEROUS_FUNCTIONS or name.startswith(_DANGEROUS_FUNCTION_PREFIXES):
        raise _Rejected(Violation.FUNCTION_NOT_ALLOWED, f"Function {shown}() is forbidden.")
    if name not in _ALLOWED_UNKNOWN_FUNCTIONS:
        raise _Rejected(
            Violation.FUNCTION_NOT_ALLOWED,
            f"Function {shown}() is not on the allow-list; use standard SQL functions.",
        )


def _check_tables(tree: exp.Expr, allowed: frozenset[str]) -> tuple[str, ...]:
    used: list[str] = []
    for table in tree.find_all(exp.Table):
        ident = table.this
        if not isinstance(ident, exp.Identifier):
            continue  # FROM some_function(...): validated as a function
        name = _normalize(ident)
        catalog, schema = table.catalog.lower(), table.db.lower()
        if schema in _SYSTEM_SCHEMAS or (not schema and name.startswith("pg_")):
            raise _Rejected(Violation.SYSTEM_CATALOG, "System catalogs are not accessible.")
        if not catalog and not schema and _refers_to_cte(table, name):
            continue
        if catalog or schema not in ("", "public") or name not in allowed:
            shown = _short(table.sql(dialect=_DIALECT), 64)
            raise _Rejected(
                Violation.TABLE_NOT_ALLOWED,
                f"Table {shown} is not allowed. Allowed tables: {', '.join(sorted(allowed))}.",
            )
        if name not in used:
            used.append(name)
    return tuple(used)


def _refers_to_cte(table: exp.Table, name: str) -> bool:
    """True if `name` resolves to a CTE visible from this table reference (Postgres scoping).

    A non-recursive CTE only sees the CTEs defined before it, so
    `WITH secret AS (SELECT * FROM secret) ...` still reads the real table `secret`.
    """
    child: exp.Expr = table
    node = table.parent
    while node is not None:
        if isinstance(node, exp.With):
            ctes = node.expressions
            if not node.args.get("recursive"):
                ctes = ctes[: ctes.index(child)] if child in ctes else ctes
            if any(_cte_name(cte) == name for cte in ctes):
                return True
        else:
            with_ = node.args.get("with_")
            if (
                isinstance(with_, exp.With)
                and with_ is not child
                and any(_cte_name(cte) == name for cte in with_.expressions)
            ):
                return True
        child, node = node, node.parent
    return False


def _cte_name(cte: exp.Expr) -> str:
    alias = cte.args.get("alias")
    ident = alias.this if isinstance(alias, exp.TableAlias) else None
    return _normalize(ident) if isinstance(ident, exp.Identifier) else cte.alias_or_name.lower()


def _enforce_limit(tree: exp.Expr, max_rows: int) -> int:
    """Inject LIMIT max_rows, or lower an existing one; non-literal limits are replaced."""
    current = tree.args.get("limit")
    count: exp.Expr | None = None
    if isinstance(current, exp.Limit):
        count = current.expression
    elif isinstance(current, exp.Fetch):
        count = current.args.get("count")
    value = max_rows
    if isinstance(count, exp.Literal) and not count.is_string and count.this.isdigit():
        value = min(int(count.this), max_rows)
    tree.set("limit", exp.Limit(expression=exp.Literal.number(value)))
    return value


def _normalize(ident: exp.Identifier) -> str:
    # Postgres folds unquoted identifiers to lower case; quoted ones are case-sensitive.
    return str(ident.this) if ident.quoted else str(ident.this).lower()


def _short(text: str, limit: int = 200) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."
