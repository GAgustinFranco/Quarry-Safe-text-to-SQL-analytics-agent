-- Demo e-commerce schema for the analytics DB. Dropped and recreated on every seed.
-- Comments are part of the contract: the schema catalog (T03) reads them as descriptions.

DROP SCHEMA IF EXISTS internal CASCADE;
DROP TABLE IF EXISTS shipments, payments, order_items, orders, payment_tokens, customers, products,
    categories CASCADE;

CREATE TABLE categories (
    category_id integer PRIMARY KEY,
    name text NOT NULL UNIQUE,
    parent_id integer REFERENCES categories (category_id)
);
COMMENT ON TABLE categories IS 'Product categories in a two-level tree (department -> category).';
COMMENT ON COLUMN categories.parent_id IS 'Parent department; NULL for top-level departments.';

CREATE TABLE products (
    product_id integer PRIMARY KEY,
    sku text NOT NULL UNIQUE,
    name text NOT NULL,
    category_id integer NOT NULL REFERENCES categories (category_id),
    unit_price numeric(10, 2) NOT NULL CHECK (unit_price > 0),
    unit_cost numeric(10, 2) NOT NULL CHECK (unit_cost > 0),
    is_active boolean NOT NULL,
    created_at timestamptz NOT NULL
);
COMMENT ON TABLE products IS 'Catalog of sellable products; always linked to a leaf category.';
COMMENT ON COLUMN products.unit_price IS 'Current list price in USD.';
COMMENT ON COLUMN products.unit_cost IS 'Unit cost in USD (margin = unit_price - unit_cost).';
COMMENT ON COLUMN products.is_active IS 'False when the product is discontinued.';

CREATE TABLE customers (
    customer_id integer PRIMARY KEY,
    first_name text NOT NULL,
    last_name text NOT NULL,
    email text NOT NULL UNIQUE,
    country text NOT NULL,
    city text NOT NULL,
    segment text NOT NULL CHECK (segment IN ('consumer', 'business')),
    marketing_opt_in boolean NOT NULL,
    signup_date date NOT NULL
);
COMMENT ON TABLE customers IS 'Registered customers (synthetic data).';
COMMENT ON COLUMN customers.segment IS 'consumer or business.';

CREATE TABLE orders (
    order_id integer PRIMARY KEY,
    customer_id integer NOT NULL REFERENCES customers (customer_id),
    order_date timestamptz NOT NULL,
    status text NOT NULL
        CHECK (status IN ('pending', 'paid', 'shipped', 'delivered', 'cancelled', 'refunded')),
    channel text NOT NULL CHECK (channel IN ('web', 'mobile', 'marketplace')),
    subtotal_amount numeric(12, 2) NOT NULL,
    discount_amount numeric(12, 2) NOT NULL,
    shipping_fee numeric(12, 2) NOT NULL,
    total_amount numeric(12, 2) NOT NULL
);
COMMENT ON TABLE orders IS 'One row per order. Revenue = total_amount of non-cancelled, non-refunded orders.';
COMMENT ON COLUMN orders.subtotal_amount IS 'Sum of order_items quantity * unit_price, before discount.';
COMMENT ON COLUMN orders.total_amount IS 'subtotal_amount - discount_amount + shipping_fee, in USD.';

CREATE TABLE order_items (
    order_item_id integer PRIMARY KEY,
    order_id integer NOT NULL REFERENCES orders (order_id),
    product_id integer NOT NULL REFERENCES products (product_id),
    quantity integer NOT NULL CHECK (quantity > 0),
    unit_price numeric(10, 2) NOT NULL
);
COMMENT ON TABLE order_items IS 'Order lines. unit_price is the price paid at order time.';

CREATE TABLE payments (
    payment_id integer PRIMARY KEY,
    order_id integer NOT NULL REFERENCES orders (order_id),
    method text NOT NULL CHECK (method IN ('card', 'paypal', 'bank_transfer', 'gift_card')),
    status text NOT NULL CHECK (status IN ('succeeded', 'failed', 'refunded')),
    amount numeric(12, 2) NOT NULL,
    paid_at timestamptz NOT NULL
);
COMMENT ON TABLE payments IS 'Payment attempts; an order may have a failed attempt before a successful one.';

CREATE TABLE shipments (
    shipment_id integer PRIMARY KEY,
    order_id integer NOT NULL UNIQUE REFERENCES orders (order_id),
    carrier text NOT NULL,
    status text NOT NULL CHECK (status IN ('in_transit', 'delivered', 'returned')),
    shipped_at timestamptz NOT NULL,
    delivered_at timestamptz
);
COMMENT ON TABLE shipments IS 'At most one shipment per order; delivered_at is NULL while in transit.';

CREATE INDEX ON products (category_id);
CREATE INDEX ON orders (customer_id);
CREATE INDEX ON orders (order_date);
CREATE INDEX ON order_items (order_id);
CREATE INDEX ON order_items (product_id);
CREATE INDEX ON payments (order_id);

-- Sensitive objects that are deliberately NOT on the allow-list. Tests prove the
-- read-only role cannot read them.
CREATE TABLE payment_tokens (
    token_id integer PRIMARY KEY,
    customer_id integer NOT NULL REFERENCES customers (customer_id),
    card_last4 text NOT NULL,
    vault_token text NOT NULL
);
COMMENT ON TABLE payment_tokens IS 'Restricted: stored payment tokens. Not readable by the agent.';

CREATE SCHEMA internal;
CREATE TABLE internal.employees (
    employee_id integer PRIMARY KEY,
    full_name text NOT NULL,
    salary numeric(12, 2) NOT NULL
);
COMMENT ON TABLE internal.employees IS 'Restricted: HR data. Not readable by the agent.';
