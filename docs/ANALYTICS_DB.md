# Analytics DB (demo e-commerce data)

The database the agent queries. Synthetic, deterministic data: a fixed random seed (`SEED = 42`) and
fixed dates (2024-01-01 → 2025-12-31, "today" = 2025-12-31) mean every seed run produces identical rows.
Code: `apps/api/src/quarry_api/analytics/` (`schema.sql`, `generate.py`, `seed.py`).

## Seed (one command)

```bash
docker compose up -d analytics-db
cd apps/api && uv run python -m quarry_api.analytics.seed
```

Drops and recreates the schema in a single transaction, bulk-loads with `COPY`, (re)creates the
read-only role and prints row counts plus a SHA-256 fingerprint of the generated data. Connection
settings come from `ANALYTICS_DB_*` env vars (see `.env.example`). Re-running is safe and idempotent.

## Schema

```mermaid
erDiagram
    categories ||--o{ categories : "parent_id"
    categories ||--o{ products : "category_id"
    customers ||--o{ orders : "customer_id"
    orders ||--|{ order_items : "order_id"
    products ||--o{ order_items : "product_id"
    orders ||--o{ payments : "order_id"
    orders ||--o| shipments : "order_id"
```

| Table | Rows | Key columns | Notes |
|---|---:|---|---|
| `categories` | 27 | `category_id`, `name`, `parent_id` | 6 departments, 21 leaf categories |
| `products` | 400 | `sku`, `category_id`, `unit_price`, `unit_cost`, `is_active`, `created_at` | Leaf category only; ~15% launched during the period |
| `customers` | 5,000 | `email`, `country`, `city`, `segment`, `marketing_opt_in`, `signup_date` | 9 countries; `segment` = consumer \| business |
| `orders` | 25,000 | `customer_id`, `order_date`, `status`, `channel`, `subtotal_amount`, `discount_amount`, `shipping_fee`, `total_amount` | `total = subtotal - discount + shipping` |
| `order_items` | 44,163 | `order_id`, `product_id`, `quantity`, `unit_price` | `sum(quantity * unit_price) = orders.subtotal_amount` |
| `payments` | 26,272 | `order_id`, `method`, `status`, `amount`, `paid_at` | Some orders have a failed attempt first |
| `shipments` | 23,329 | `order_id` (unique), `carrier`, `status`, `shipped_at`, `delivered_at` | `delivered_at` NULL while in transit |

Enumerations: `orders.status` ∈ pending, paid, shipped, delivered, cancelled, refunded;
`orders.channel` ∈ web, mobile, marketplace; `payments.method` ∈ card, paypal, bank_transfer,
gift_card; `payments.status` ∈ succeeded, failed, refunded; `shipments.status` ∈ in_transit,
delivered, returned. Money is `numeric` in USD; timestamps are `timestamptz` (UTC).

Realism built in: order volume grows ~60% over two years with November/December peaks and busier
weekends; customers and products follow skewed (long-tail) popularity; recent orders are still
pending/paid/shipped; ~6% of older orders are cancelled and ~4% refunded (shipment `returned`).
Revenue convention: sum of `orders.total_amount` excluding cancelled and refunded orders.
Table and column comments (`COMMENT ON`) are stored in the DB for the schema catalog.

## Access control

| Object | `quarry_readonly` |
|---|---|
| The 7 tables above | `SELECT` only (allow-list in `seed.py: ALLOWED_TABLES`) |
| `public.payment_tokens` | no access (restricted, decoy for tests) |
| `internal.*` (e.g. `internal.employees`) | no access (no schema `USAGE`) |
| Create tables / temp tables | denied (`CREATE`/`TEMP` revoked from `PUBLIC`) |

The role is `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS`, `CONNECTION LIMIT 10`,
with role defaults `default_transaction_read_only = on`, `statement_timeout = 15s`,
`search_path = public`. The read-only default is defense in depth only: a session can turn it off,
so privileges are what actually block writes (tested). Integration tests:
`apps/api/tests/test_analytics_readonly_integration.py`.

Known limitation: PostgreSQL lets every role read `pg_catalog`/`information_schema` metadata (names,
not data of restricted tables). Blocking catalog access in generated SQL is the validator's job (T05).

## Bring your own database (`ANALYTICS_SOURCE=external`)

Point the read-only settings (`ANALYTICS_DB_HOST/PORT/NAME/READONLY_USER/READONLY_PASSWORD`,
`ANALYTICS_DB_SSLMODE`) at your Postgres and list the tables the agent may query in
`ANALYTICS_ALLOWED_TABLES` (unqualified `public` tables, required). Create a dedicated role, ideally
on a read replica:

```sql
CREATE ROLE quarry_readonly LOGIN PASSWORD '...' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
GRANT CONNECT ON DATABASE mydb TO quarry_readonly;
GRANT USAGE ON SCHEMA public TO quarry_readonly;
GRANT SELECT ON sales, regions TO quarry_readonly;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;          -- default before PostgreSQL 15
ALTER ROLE quarry_readonly SET default_transaction_read_only = on;
ALTER ROLE quarry_readonly SET statement_timeout = '15s';
```

Check it with `uv run python -m quarry_api.analytics.datasource` (exit code 1 on failure), then run
the catalog refresh. The check (`analytics/datasource.py`) only reads role attributes and privilege
functions. It fails on superuser/CREATEDB/CREATEROLE/REPLICATION/BYPASSRLS, membership in
`pg_write_all_data` or the server-file/program roles, CREATE on the database or any schema, any
table/column write grant, writable sequences, or an allow-listed table the role cannot SELECT. A
missing read-only default, timeout or TEMP revoke is a warning. The agent and the catalog refresh
refuse a failing role (fail closed, also for the demo DB), and `GET /datasource` feeds the web banner
that shows failures and warnings. The same validator, cost gate and read-only executor apply.

Warnings shown for every external DB: queries hit the live database, and schema metadata,
low-cardinality text values and result rows are sent to the configured LLM provider.
