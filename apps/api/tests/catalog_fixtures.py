"""A small hand-built schema snapshot shared by catalog tests."""

from quarry_api.catalog.introspect import ColumnInfo, ForeignKeyInfo, TableInfo

ORDERS_FK = ForeignKeyInfo(
    "orders_customer_id_fkey", "orders", ("customer_id",), "customers", ("customer_id",)
)

SNAPSHOT = [
    TableInfo(
        "customers",
        "Registered customers.",
        (
            ColumnInfo("customer_id", "integer", False, True, None),
            ColumnInfo("email", "text", False, False, None),
        ),
    ),
    TableInfo(
        "orders",
        "One row per order.",
        (
            ColumnInfo("order_id", "integer", False, True, None),
            ColumnInfo("customer_id", "integer", False, False, None),
            ColumnInfo("status", "text", False, False, "Order lifecycle.", ("paid", "pending")),
        ),
        (ORDERS_FK,),
    ),
]
