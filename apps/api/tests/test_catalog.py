from dataclasses import replace

from catalog_fixtures import SNAPSHOT

from quarry_api.catalog.introspect import SAMPLE_LIMIT, SAMPLE_MAX_CHARS, pick_samples
from quarry_api.catalog.refresh import column_document, content_hash, table_document

CUSTOMERS, ORDERS = SNAPSHOT


def test_pick_samples_keeps_low_cardinality_values() -> None:
    assert pick_samples(["paid", "pending"]) == ("paid", "pending")


def test_pick_samples_drops_high_cardinality_columns() -> None:
    emails = [f"user{i}@example.com" for i in range(SAMPLE_LIMIT + 1)]
    assert pick_samples(emails) == ()


def test_pick_samples_truncates_long_values() -> None:
    (value,) = pick_samples(["x" * 500])
    assert len(value) == SAMPLE_MAX_CHARS


def test_table_document_lists_columns_and_joins() -> None:
    document = table_document(ORDERS)
    assert document.splitlines() == [
        "Table orders: One row per order.",
        "Columns: order_id, customer_id, status",
        "Joins customers on orders.customer_id = customers.customer_id",
    ]


def test_table_document_without_description() -> None:
    table = replace(CUSTOMERS, description=None)
    assert table_document(table).splitlines()[0] == "Table customers: no description"


def test_column_document_includes_description_fk_and_values() -> None:
    customer_id, status = ORDERS.columns[1], ORDERS.columns[2]
    assert column_document(ORDERS, customer_id).splitlines() == [
        "Column orders.customer_id (integer, not null)",
        "References customers.customer_id",
    ]
    assert column_document(ORDERS, status).splitlines() == [
        "Column orders.status (text, not null)",
        "Order lifecycle.",
        "Values: paid, pending",
    ]


def test_column_document_marks_primary_key() -> None:
    assert column_document(ORDERS, ORDERS.columns[0]) == (
        "Column orders.order_id (integer, primary key, not null)"
    )


def test_content_hash_depends_on_model_and_document() -> None:
    assert content_hash("m1", "doc") == content_hash("m1", "doc")
    assert content_hash("m1", "doc") != content_hash("m2", "doc")
    assert content_hash("m1", "doc") != content_hash("m1", "doc2")
