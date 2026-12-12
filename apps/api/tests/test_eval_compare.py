"""Execution-match rules of the eval harness (quarry_api.evals.compare)."""

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from quarry_api.evals.compare import compare_results


def match(
    agent: Sequence[tuple[Any, ...]],
    gold: Sequence[tuple[Any, ...]],
    *,
    order_matters: bool = False,
    truncated: bool = False,
) -> tuple[bool, str | None]:
    width = len(gold[0]) if gold else 1
    columns = tuple(f"a{i}" for i in range(len(agent[0]) if agent else width))
    result = compare_results(
        agent,
        columns,
        gold,
        tuple(f"g{i}" for i in range(width)),
        order_matters=order_matters,
        truncated=truncated,
    )
    return result.ok, result.reason


def test_aliases_are_ignored_and_numeric_types_are_equivalent() -> None:
    assert match([("north", 3, 2.5)], [("north", Decimal("3"), Decimal("2.50"))]) == (True, None)


def test_numbers_match_within_two_decimal_rounding() -> None:
    assert match([(0.123456,)], [(Decimal("0.12"),)])[0]
    assert match([(33.335,)], [(Decimal("33.33"),)])[0]
    assert not match([(0.14,)], [(Decimal("0.12"),)])[0]
    assert match([(1_234_567.891,)], [(Decimal("1234567.89"),)])[0]


def test_a_percentage_is_not_the_same_as_a_ratio() -> None:
    assert not match([(25.0,)], [(Decimal("0.25"),)])[0]


def test_booleans_are_not_numbers_and_null_only_equals_null() -> None:
    assert not match([(1,)], [(True,)])[0]
    assert not match([(0,)], [(None,)])[0]
    assert match([(None, True)], [(None, True)])[0]


def test_timestamps_compare_in_utc_and_dates_as_midnight() -> None:
    month = datetime(2025, 3, 1, tzinfo=UTC)
    minus3 = timezone(timedelta(hours=-3))
    assert match([(date(2025, 3, 1),)], [(month,)])[0]
    assert match([(datetime(2025, 2, 28, 21, 0, tzinfo=minus3),)], [(month,)])[0]
    assert match([(datetime(2025, 3, 1),)], [(month,)])[0]
    assert not match([(date(2025, 4, 1),)], [(month,)])[0]


def test_strings_are_stripped_but_case_sensitive() -> None:
    assert match([(" Books ",)], [("Books",)])[0]
    assert not match([("books",)], [("Books",)])[0]


def test_rows_are_a_multiset_unless_order_matters() -> None:
    agent = [("b", 2), ("a", 1)]
    gold = [("a", 1), ("b", 2)]
    assert match(agent, gold) == (True, None)
    assert match(agent, gold, order_matters=True) == (False, "same rows, different order")
    assert match(gold, gold, order_matters=True) == (True, None)


def test_duplicates_count() -> None:
    assert not match([(1,), (1,), (2,)], [(1,), (2,), (2,)])[0]


def test_row_and_column_counts_must_be_equal() -> None:
    assert match([(1,)], [(1,), (2,)]) == (False, "row count 1 != gold 2")
    assert match([(1, "x")], [(1,)]) == (False, "column count 2 != gold 1")


def test_columns_may_come_in_another_order() -> None:
    agent = [(Decimal("10.5"), "north"), (Decimal("7"), "south")]
    gold = [("south", 7.0), ("north", 10.5)]
    assert match(agent, gold) == (True, None)
    assert match(list(reversed(agent)), gold, order_matters=True)[0]


def test_rows_equal_within_tolerance_match_even_when_rounding_reorders_them() -> None:
    agent = [(0.004, "b"), (0.006, "a")]
    gold = [(0.01, "b"), (0.0, "a")]
    assert match(agent, gold) == (True, None)


def test_a_truncated_result_never_matches() -> None:
    assert match([(1,)], [(1,)], truncated=True) == (False, "agent result was truncated")


def test_different_values_report_why() -> None:
    assert match([(1,)], [(2,)]) == (False, "values differ")
