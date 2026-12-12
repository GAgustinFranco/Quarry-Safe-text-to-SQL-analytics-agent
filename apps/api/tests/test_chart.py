"""Chart recommendation: the rule table, and the LLM fallback only for ambiguous shapes."""

import datetime
import json
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from quarry_api.agent.chart import (
    MAX_CATEGORIES,
    ChartChoice,
    ChartSpec,
    ColumnKind,
    column_kinds,
    recommend_chart,
    rule_chart,
)
from quarry_api.providers.fake import FakeLLM
from quarry_api.sql.executor import QueryResult

D1, D2 = datetime.date(2025, 1, 1), datetime.date(2025, 2, 1)


def result(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> QueryResult:
    return QueryResult(tuple(columns), [tuple(r) for r in rows], truncated=None, elapsed_ms=1.0)


def spec(**kwargs: Any) -> ChartSpec:
    return ChartSpec(source="rules", **kwargs)


CATEGORIES = [(f"c{i}", i) for i in range(MAX_CATEGORIES)]

RULES: list[tuple[str, QueryResult, ChartSpec]] = [
    ("empty result", result(["n"], []), spec(type="table")),
    ("no numeric column", result(["name", "city"], [("a", "x"), ("b", "y")]), spec(type="table")),
    ("bool is not numeric", result(["flag"], [(True,), (False,)]), spec(type="table")),
    ("all-null column", result(["n"], [(None,), (None,)]), spec(type="table")),
    ("single value", result(["n"], [(42,)]), spec(type="single_value", y=["n"])),
    (
        "single value with label",
        result(["region", "revenue"], [("EU", Decimal("9.5"))]),
        spec(type="single_value", y=["revenue"]),
    ),
    ("one record of numbers", result(["a", "b"], [(1, 2)]), spec(type="table")),
    (
        "time series",
        result(["month", "revenue"], [(D1, Decimal("1.5")), (D2, None)]),
        spec(type="line", x="month", y=["revenue"]),
    ),
    (
        "time series with datetime and two measures",
        result(
            ["ts", "orders", "revenue"],
            [(datetime.datetime(2025, 1, 1, 8), 3, 1.5), (datetime.datetime(2025, 1, 2), 4, 2.0)],
        ),
        spec(type="line", x="ts", y=["orders", "revenue"]),
    ),
    (
        "categorical comparison",
        result(["country", "customers"], [("AR", 10), ("UY", 4)]),
        spec(type="bar", x="country", y=["customers"]),
    ),
    (
        "comparison at the category cap",
        result(["c", "n"], CATEGORIES),
        spec(type="bar", x="c", y=["n"]),
    ),
    (
        "distribution",
        result(["amount"], [(Decimal("1.0"),), (Decimal("2.5"),), (3,)]),
        spec(type="histogram", x="amount"),
    ),
]

AMBIGUOUS: list[tuple[str, QueryResult]] = [
    ("too many categories", result(["c", "n"], [*CATEGORIES, ("extra", 1)])),
    ("two numerics", result(["price", "qty"], [(1, 2), (3, 4)])),
    ("time + category + measure", result(["m", "c", "n"], [(D1, "a", 1), (D2, "b", 2)])),
    ("two categories + measure", result(["a", "b", "n"], [("x", "y", 1), ("z", "w", 2)])),
    ("two dates + measure", result(["start", "end", "n"], [(D1, D2, 1), (D2, D1, 2)])),
]


@pytest.mark.parametrize(("case", "res", "expected"), RULES, ids=[r[0] for r in RULES])
async def test_rule_table_needs_no_llm(case: str, res: QueryResult, expected: ChartSpec) -> None:
    llm = FakeLLM([])  # any call would raise "script exhausted" and degrade to a default table
    chart, usages = await recommend_chart(res, "question", llm)

    assert chart == expected
    assert llm.calls == [] and usages == []


@pytest.mark.parametrize(("case", "res"), AMBIGUOUS, ids=[a[0] for a in AMBIGUOUS])
def test_ambiguous_shapes_have_no_rule(case: str, res: QueryResult) -> None:
    assert rule_chart(res) is None


def test_column_kinds() -> None:
    res = result(["d", "n", "s", "mixed"], [(D1, 1, "a", 1), (None, Decimal(2), None, "x")])
    assert column_kinds(res) == {
        "d": ColumnKind.TEMPORAL,
        "n": ColumnKind.NUMERIC,
        "s": ColumnKind.CATEGORICAL,
        "mixed": ColumnKind.CATEGORICAL,
    }


MULTI_SERIES = result(["month", "country", "revenue"], [(D1, "AR", 1.0), (D2, "UY", 2.0)])


async def test_ambiguous_shape_uses_the_llm_with_columns_but_no_row_values() -> None:
    reply = json.dumps({"type": "line", "x": "month", "y": ["revenue"], "series": "country"})
    llm = FakeLLM([reply])
    chart, usages = await recommend_chart(MULTI_SERIES, "Revenue per country by month", llm)

    assert chart == ChartSpec(type="line", x="month", y=["revenue"], series="country", source="llm")
    assert len(llm.calls) == 1 and len(usages) == 1
    prompt = llm.calls[0][-1].content
    assert "<columns>" in prompt and '"country": "categorical"' in prompt
    assert "UY" not in prompt and "2025" not in prompt  # data values never reach the prompt


@pytest.mark.parametrize(
    "reply",
    [
        {"type": "bar", "x": "nope", "y": ["revenue"]},  # unknown column
        {"type": "line", "x": "month", "y": ["country"]},  # non-numeric y
        {"type": "bar", "x": "revenue", "y": ["revenue"]},  # numeric x, duplicated column
        {"type": "histogram", "x": "country"},  # histogram of categories
        {"type": "line", "x": "month", "y": ["revenue"], "series": "month"},  # temporal series
    ],
)
async def test_llm_choice_that_does_not_fit_the_columns_degrades_to_table(
    reply: dict[str, Any],
) -> None:
    llm = FakeLLM([json.dumps(reply)])
    chart, usages = await recommend_chart(MULTI_SERIES, "q", llm)

    assert chart == ChartSpec(type="table", source="default")
    assert len(usages) == 1


async def test_provider_failure_degrades_to_table() -> None:
    llm = FakeLLM(["not json", "still not json"])
    chart, usages = await recommend_chart(MULTI_SERIES, "q", llm)

    assert chart == ChartSpec(type="table", source="default")
    assert usages == [] and len(llm.calls) == 2


@pytest.mark.parametrize(
    "payload",
    [
        {"type": "line", "y": ["n"]},  # x missing
        {"type": "table", "x": "a"},  # x not allowed
        {"type": "bar", "x": "a"},  # y missing
        {"type": "histogram", "x": "a", "y": ["n"]},  # y not allowed
        {"type": "single_value", "y": ["a", "b"]},  # one value only
        {"type": "scatter", "x": "a", "y": ["n"], "series": "s"},  # series only for line/bar
        {"type": "pie", "x": "a", "y": ["n"]},  # unknown type
    ],
)
def test_chart_choice_rejects_inconsistent_axes(payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ChartChoice.model_validate(payload)
