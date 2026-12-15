"""Pure generator tests: no DB needed, so they run in CI."""

from datetime import date, datetime
from decimal import Decimal

import pytest

from quarry_api.analytics.generate import AS_OF, COLUMNS, START, Dataset, generate
from quarry_api.analytics.seed import ALLOWED_TABLES, REVOKED_ATTRIBUTES, revoked_attribute_clauses


@pytest.fixture(scope="module")
def data() -> Dataset:
    return generate()


def test_same_seed_gives_identical_data(data: Dataset) -> None:
    assert generate().fingerprint() == data.fingerprint()


def test_different_seed_gives_different_data(data: Dataset) -> None:
    assert generate(seed=7).fingerprint() != data.fingerprint()


def test_volume_and_shape(data: Dataset) -> None:
    counts = data.counts()
    assert counts["orders"] == 25_000
    assert counts["order_items"] > 40_000
    for name, rows in data.tables.items():
        assert all(len(row) == len(COLUMNS[name]) for row in rows), name


def test_orders_span_two_years_and_respect_signup(data: Dataset) -> None:
    signup = {row[0]: row[8] for row in data.tables["customers"]}
    order_dates: list[datetime] = []
    for row in data.tables["orders"]:
        ordered_at, customer_id = row[2], row[1]
        assert isinstance(ordered_at, datetime)
        signup_date = signup[customer_id]
        assert isinstance(signup_date, date)
        assert ordered_at.date() >= signup_date
        order_dates.append(ordered_at)
    assert min(order_dates) >= START
    assert max(order_dates) <= AS_OF
    assert (max(order_dates) - min(order_dates)).days >= 700


def test_order_totals_are_consistent(data: Dataset) -> None:
    line_totals: dict[object, Decimal] = {}
    for _, order_id, _, quantity, unit_price in data.tables["order_items"]:
        assert isinstance(quantity, int) and isinstance(unit_price, Decimal)
        line_totals[order_id] = line_totals.get(order_id, Decimal(0)) + quantity * unit_price
    for order_id, *_, subtotal, discount, shipping, total in data.tables["orders"]:
        assert line_totals[order_id] == subtotal
        assert isinstance(subtotal, Decimal) and isinstance(discount, Decimal)
        assert isinstance(shipping, Decimal)
        assert total == subtotal - discount + shipping


def test_restricted_tables_are_not_allow_listed() -> None:
    assert set(ALLOWED_TABLES) <= set(COLUMNS)
    assert "payment_tokens" not in ALLOWED_TABLES
    assert not any(name.startswith("internal.") for name in ALLOWED_TABLES)


def test_fresh_role_only_needs_noinherit() -> None:
    # CREATE ROLE defaults: only INHERIT is on. Neon refuses a no-op NOSUPERUSER from its owner.
    current = dict.fromkeys(REVOKED_ATTRIBUTES, False) | {"rolinherit": True}

    assert revoked_attribute_clauses(current) == ["NOINHERIT"]


def test_every_held_attribute_is_revoked() -> None:
    current = dict.fromkeys(REVOKED_ATTRIBUTES, True)

    assert revoked_attribute_clauses(current) == list(REVOKED_ATTRIBUTES.values())
    assert revoked_attribute_clauses(dict.fromkeys(REVOKED_ATTRIBUTES, False)) == []
