"""Schema retrieval and its recall eval, on in-memory catalogs (no DB)."""

import pytest
from catalog_fixtures import ORDERS_FK, SNAPSHOT

from quarry_api.analytics.seed import ALLOWED_TABLES
from quarry_api.catalog.introspect import ColumnInfo, ForeignKeyInfo, TableInfo
from quarry_api.catalog.retrieval import (
    Bm25,
    RetrievedColumn,
    RetrievedSchema,
    RetrievedTable,
    SchemaRetriever,
    build_catalog,
    cosine,
    rrf,
    tokenize,
)
from quarry_api.catalog.retrieval_eval import GoldQuery, evaluate, gold_refs, load_gold, run_eval
from quarry_api.providers.embeddings import FakeEmbedder
from quarry_api.sql.validator import validate_sql

ITEMS_FK = ForeignKeyInfo(
    "items_order_id_fkey", "order_items", ("order_id",), "orders", ("order_id",)
)
WIDE_SNAPSHOT = [
    *SNAPSHOT,
    TableInfo(
        "order_items",
        "Order lines.",
        (
            ColumnInfo("order_item_id", "integer", False, True, None),
            ColumnInfo("order_id", "integer", False, False, None),
            ColumnInfo("quantity", "integer", False, False, "Units bought."),
        ),
        (ITEMS_FK,),
    ),
    TableInfo(
        "shipments",
        "Parcels sent by a carrier.",
        (
            ColumnInfo("shipment_id", "integer", False, True, None),
            ColumnInfo("carrier", "text", False, False, None, ("dhl", "ups")),
        ),
    ),
]


async def _retriever(**kwargs: int) -> SchemaRetriever:
    embedder = FakeEmbedder()
    return SchemaRetriever(await build_catalog(WIDE_SNAPSHOT, embedder), embedder, **kwargs)


# --- building blocks ------------------------------------------------------------------------------


def test_tokenize_splits_identifiers_folds_plurals_and_drops_stopwords() -> None:
    assert tokenize("How many Orders per order_status in categories?") == [
        "order",
        "order",
        "statu",
        "category",
    ]
    assert tokenize("address of the boss") == ["address", "boss"]


def test_bm25_scores_only_matching_documents_and_prefers_rarer_terms() -> None:
    bm25 = Bm25([["order", "statu"], ["customer", "email"], ["order", "date"]])
    scores = bm25.scores(["order", "email"])
    assert scores[1] > scores[0] > 0 and scores[0] == pytest.approx(scores[2])
    assert bm25.scores(["missing"]) == [0.0, 0.0, 0.0]


def test_rrf_and_cosine() -> None:
    fused = rrf([[2, 0, 1], [0]], size=3, k=1)
    assert fused == pytest.approx([1 / 3 + 1 / 2, 1 / 4, 1 / 2])
    assert cosine([1.0, 0.0], [2.0, 0.0]) == pytest.approx(1.0)
    assert cosine([0.0, 0.0], [1.0, 0.0]) == 0.0


async def test_build_catalog_embeds_the_refresh_documents() -> None:
    catalog = await build_catalog(SNAPSHOT, FakeEmbedder())
    orders = catalog.table("orders")
    assert orders.document.startswith("Table orders: One row per order.")
    assert orders.foreign_keys == (ORDERS_FK,)
    status = next(c for c in orders.columns if c.name == "status")
    (expected,) = await FakeEmbedder().embed([status.document])
    assert status.embedding == tuple(expected) and status.sample_values == ("paid", "pending")


# --- retrieval ------------------------------------------------------------------------------------


async def test_retrieve_ranks_matching_table_first_and_adds_fk_neighbours() -> None:
    retriever = await _retriever(top_tables=1, max_tables=4)
    schema = await retriever.retrieve("How many orders are pending, by status?")

    assert schema.tables[0].name == "orders" and not schema.tables[0].via_fk
    assert {t.name for t in schema.tables if t.via_fk} == {"customers", "order_items"}
    assert "shipments" not in schema.table_names
    assert set(schema.joins) == {ORDERS_FK, ITEMS_FK}


async def test_fk_expansion_is_capped_by_max_tables() -> None:
    retriever = await _retriever(top_tables=1, max_tables=2)
    schema = await retriever.retrieve("orders by status")
    assert len(schema.tables) == 2 and schema.tables[0].name == "orders"


async def test_column_pruning_keeps_keys_needed_for_joins() -> None:
    retriever = await _retriever(top_tables=1, max_tables=2, max_columns=1)
    schema = await retriever.retrieve("customer email")

    assert [t.name for t in schema.tables] == ["customers", "orders"]
    orders = next(t for t in schema.tables if t.name == "orders")
    # PK and FK source column survive even though only one column is kept by score.
    assert {"order_id", "customer_id"} <= {c.name for c in orders.columns}
    assert "customers.customer_id" in schema.column_names


async def test_keyword_hit_on_sample_values_finds_the_table() -> None:
    retriever = await _retriever(top_tables=1, max_tables=1)
    schema = await retriever.retrieve("parcels shipped with dhl")
    assert schema.table_names == {"shipments"}


async def test_render_lists_tables_columns_values_and_joins() -> None:
    retriever = await _retriever(top_tables=1, max_tables=2)
    text = (await retriever.retrieve("order status")).render()
    assert "TABLE orders -- One row per order." in text
    assert "  status text -- Order lifecycle. [values: paid, pending]" in text
    assert "  order_id integer PK" in text
    assert "JOINS" in text


# --- recall eval ----------------------------------------------------------------------------------


def test_gold_refs_reads_tables_and_qualified_columns() -> None:
    tables, columns = gold_refs(
        "SELECT customers.country, SUM(orders.total_amount) FROM orders "
        "JOIN customers ON orders.customer_id = customers.customer_id GROUP BY customers.country"
    )
    assert tables == {"orders", "customers"}
    assert columns == {
        "customers.country",
        "orders.total_amount",
        "orders.customer_id",
        "customers.customer_id",
    }
    with pytest.raises(ValueError, match="qualified"):
        gold_refs("SELECT country FROM customers")


def test_gold_set_is_valid_safe_sql_over_the_allow_list() -> None:
    gold = load_gold()
    assert len(gold) >= 20
    covered = set().union(*(query.tables for query in gold))
    assert covered == set(ALLOWED_TABLES)
    for query in gold:
        assert validate_sql(query.sql).ok, query.question


def _schema(tables: dict[str, list[str]]) -> RetrievedSchema:
    return RetrievedSchema(
        tuple(
            RetrievedTable(
                name,
                None,
                0.0,
                False,
                tuple(RetrievedColumn(c, "text", False, None, (), 0.0) for c in columns),
            )
            for name, columns in tables.items()
        )
    )


def test_evaluate_micro_averages_recall_and_lists_misses() -> None:
    gold = [
        GoldQuery("q1", "", frozenset({"a", "b"}), frozenset({"a.x", "b.y"})),
        GoldQuery("q2", "", frozenset({"a"}), frozenset({"a.x"})),
    ]
    retrieved = [_schema({"a": ["x"]}), _schema({"a": ["x"], "c": []})]

    report = evaluate(gold, retrieved)

    assert report.table_recall == pytest.approx(2 / 3)
    assert report.column_recall == pytest.approx(2 / 3)
    assert report.all_tables_rate == pytest.approx(0.5)
    assert report.avg_tables == pytest.approx(1.5)
    assert [(m.question, m.tables, m.columns) for m in report.misses] == [
        ("q1", frozenset({"b"}), frozenset({"b.y"}))
    ]
    assert "table recall:     66.7%" in report.format()


async def test_run_eval_on_the_small_snapshot() -> None:
    retriever = await _retriever(top_tables=1, max_tables=2)
    sql = "SELECT orders.status, COUNT(*) FROM orders GROUP BY orders.status"
    tables, columns = gold_refs(sql)
    report = await run_eval(retriever, [GoldQuery("orders per status", sql, tables, columns)])
    assert report.table_recall == 1.0 and report.column_recall == 1.0
