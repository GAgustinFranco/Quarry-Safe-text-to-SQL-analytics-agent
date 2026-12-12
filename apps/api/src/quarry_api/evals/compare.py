"""Execution match: does the agent's result set equal the gold result set?

Rules (documented in `evals/README.md`):

- Column names are ignored (aliases do not matter); the column count must be equal. Columns may
  come in another order: if the positional comparison fails, agent columns are paired with gold
  columns that hold the same values.
- Rows are compared as a multiset (order-insensitive) unless the item has `order_matters`; then
  row order must match too. Row counts must be equal (no extra or missing rows, duplicates count).
- Numbers (int, float, Decimal) are compared as floats with an absolute tolerance of 0.01 (gold
  rounds ratios and averages to 2 decimals; the agent may not) and a relative one of 1e-6.
  Booleans are not numbers. A ratio and the same value as a percentage (0.25 vs 25) differ.
- Timestamps are compared in UTC; a naive timestamp is taken as UTC and a date as midnight, so
  `date_trunc('month', ...)` (timestamptz) equals the same month as a date.
- Strings are compared after stripping surrounding spaces; NULL equals only NULL.
- A truncated agent result never matches (it is incomplete).
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

ABS_TOL = 0.01
REL_TOL = 1e-6
# Above this many rows, skip the quadratic greedy matching after a failed sorted comparison.
_MAX_GREEDY_ROWS = 2_000

Row = tuple[Any, ...]


@dataclass(frozen=True)
class Match:
    ok: bool
    reason: str | None = None  # why it did not match (None when ok)


def normalize(value: Any) -> Any:
    """Map DB values of equivalent meaning to one Python type."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int | float | Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if isinstance(value, str):
        return value.strip()
    return value


def _is_number(value: Any) -> bool:
    return isinstance(value, float)  # after normalize(), every number is a float


def cells_equal(a: Any, b: Any) -> bool:
    """Equality of two normalized cells, with the numeric tolerance."""
    if isinstance(a, bool) or isinstance(b, bool):  # Python would say True == 1.0
        return type(a) is type(b) and a == b
    if _is_number(a) and _is_number(b):
        if math.isnan(a) or math.isnan(b):
            return math.isnan(a) and math.isnan(b)
        return math.isclose(a, b, rel_tol=REL_TOL, abs_tol=ABS_TOL)
    return bool(a == b)


def _sort_key(value: Any) -> tuple[int, Any]:
    """A total order over mixed normalized cells; numbers are rounded so near values group."""
    if value is None:
        return (0, 0)
    if isinstance(value, bool):
        return (1, int(value))
    if _is_number(value):
        return (2, 0.0 if math.isnan(value) else round(value, 2))
    if isinstance(value, datetime):
        return (3, value.isoformat())
    if isinstance(value, str):
        return (4, value)
    return (5, repr(value))


def _rows_equal(a: Row, b: Row) -> bool:
    return all(cells_equal(x, y) for x, y in zip(a, b, strict=True))


def _multiset_equal(agent: list[Row], gold: list[Row]) -> bool:
    def key(row: Row) -> tuple[tuple[int, Any], ...]:
        return tuple(_sort_key(v) for v in row)

    pairs = zip(sorted(agent, key=key), sorted(gold, key=key), strict=True)
    if all(_rows_equal(a, g) for a, g in pairs):
        return True
    if len(gold) > _MAX_GREEDY_ROWS:
        return False
    # Sorting by rounded values can split rows that are equal within tolerance: match greedily.
    unmatched = list(agent)
    for row in gold:
        for i, candidate in enumerate(unmatched):
            if _rows_equal(candidate, row):
                del unmatched[i]
                break
        else:
            return False
    return True


def _column_order(agent: list[Row], gold: list[Row], width: int) -> list[int] | None:
    """Agent column index for each gold column, paired by their (rounded) sorted values."""

    def signature(rows: list[Row], col: int) -> tuple[tuple[int, Any], ...]:
        return tuple(sorted(_sort_key(row[col]) for row in rows))

    agent_sigs = [signature(agent, c) for c in range(width)]
    order: list[int] = []
    for col in range(width):
        target = signature(gold, col)
        free = [c for c in range(width) if c not in order and agent_sigs[c] == target]
        if not free:
            return None
        order.append(free[0])
    return order


def compare_results(
    agent_rows: Sequence[Sequence[Any]],
    agent_columns: Sequence[str],
    gold_rows: Sequence[Sequence[Any]],
    gold_columns: Sequence[str],
    *,
    order_matters: bool,
    truncated: bool = False,
) -> Match:
    """Execution match of an agent result against the gold result (see the module rules)."""
    if truncated:
        return Match(False, "agent result was truncated")
    width = len(gold_columns)
    if len(agent_columns) != width:
        return Match(False, f"column count {len(agent_columns)} != gold {width}")
    if len(agent_rows) != len(gold_rows):
        return Match(False, f"row count {len(agent_rows)} != gold {len(gold_rows)}")
    agent = [tuple(normalize(v) for v in row) for row in agent_rows]
    gold = [tuple(normalize(v) for v in row) for row in gold_rows]

    def equal(rows: list[Row]) -> bool:
        if order_matters:
            return all(_rows_equal(a, g) for a, g in zip(rows, gold, strict=True))
        return _multiset_equal(rows, gold)

    if equal(agent):
        return Match(True)
    order = _column_order(agent, gold, width)
    rows = agent if order is None else [tuple(row[c] for c in order) for row in agent]
    if order is not None and order != list(range(width)) and equal(rows):
        return Match(True)
    if order_matters and _multiset_equal(rows, gold):
        return Match(False, "same rows, different order")
    return Match(False, "values differ")
