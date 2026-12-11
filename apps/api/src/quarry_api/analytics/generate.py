"""Deterministic synthetic e-commerce data for the analytics DB.

Pure Python, no DB access: the same seed always yields the same rows (money is computed in integer
cents and dates come from fixed constants, never from "now"), so the data can be fingerprinted.
"""

import bisect
import hashlib
import itertools
import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

SEED = 42
START = datetime(2024, 1, 1, tzinfo=UTC)
AS_OF = datetime(2025, 12, 31, 23, 59, 59, tzinfo=UTC)  # "today" in the demo data
N_CUSTOMERS = 5_000
N_PRODUCTS = 400
N_ORDERS = 25_000

Row = tuple[object, ...]

# Insert order respects foreign keys. Column order matches each row tuple.
COLUMNS: dict[str, tuple[str, ...]] = {
    "categories": ("category_id", "name", "parent_id"),
    "products": (
        "product_id", "sku", "name", "category_id", "unit_price", "unit_cost", "is_active",
        "created_at",
    ),
    "customers": (
        "customer_id", "first_name", "last_name", "email", "country", "city", "segment",
        "marketing_opt_in", "signup_date",
    ),
    "orders": (
        "order_id", "customer_id", "order_date", "status", "channel", "subtotal_amount",
        "discount_amount", "shipping_fee", "total_amount",
    ),
    "order_items": ("order_item_id", "order_id", "product_id", "quantity", "unit_price"),
    "payments": ("payment_id", "order_id", "method", "status", "amount", "paid_at"),
    "shipments": ("shipment_id", "order_id", "carrier", "status", "shipped_at", "delivered_at"),
    "payment_tokens": ("token_id", "customer_id", "card_last4", "vault_token"),
    "internal.employees": ("employee_id", "full_name", "salary"),
}  # fmt: skip

# department -> (price range in cents, {leaf category: product nouns})
CATALOG: dict[str, tuple[tuple[int, int], dict[str, list[str]]]] = {
    "Electronics": ((1_999, 149_999), {
        "Smartphones": ["Smartphone", "Phone Case", "Charger"],
        "Laptops": ["Laptop", "Laptop Stand", "Docking Station"],
        "Audio": ["Headphones", "Earbuds", "Speaker"],
        "Cameras": ["Camera", "Lens", "Tripod"],
    }),
    "Home & Kitchen": ((999, 59_999), {
        "Cookware": ["Frying Pan", "Saucepan", "Knife Set"],
        "Furniture": ["Desk", "Office Chair", "Bookshelf"],
        "Bedding": ["Duvet", "Pillow", "Sheet Set"],
        "Appliances": ["Blender", "Coffee Maker", "Air Fryer"],
    }),
    "Sports & Outdoors": ((899, 79_999), {
        "Fitness": ["Yoga Mat", "Dumbbell Set", "Resistance Bands"],
        "Camping": ["Tent", "Sleeping Bag", "Headlamp"],
        "Cycling": ["Bike Helmet", "Bike Light", "Water Bottle"],
    }),
    "Fashion": ((1_299, 24_999), {
        "Men's Clothing": ["T-Shirt", "Jacket", "Jeans"],
        "Women's Clothing": ["Dress", "Blouse", "Coat"],
        "Shoes": ["Sneakers", "Boots", "Sandals"],
        "Accessories": ["Backpack", "Watch", "Sunglasses"],
    }),
    "Books": ((699, 5_999), {
        "Fiction": ["Novel", "Thriller", "Short Stories"],
        "Non-fiction": ["Biography", "History Book", "Cookbook"],
        "Children's Books": ["Picture Book", "Activity Book", "Story Collection"],
    }),
    "Beauty": ((599, 12_999), {
        "Skincare": ["Moisturizer", "Serum", "Sunscreen"],
        "Makeup": ["Lipstick", "Mascara", "Foundation"],
        "Fragrance": ["Eau de Parfum", "Body Mist", "Cologne"],
    }),
}  # fmt: skip
BRANDS = ["Northwind", "Contoso", "Fabrikam", "Lumen", "Apex", "Verde", "Orbit", "Kestrel"]
ADJECTIVES = ["Classic", "Pro", "Essential", "Ultra", "Compact", "Premium", "Eco", "Everyday"]

FIRST_NAMES = [
    "James", "Mary", "John", "Patricia", "Robert", "Jennifer", "Michael", "Linda", "David",
    "Elizabeth", "William", "Barbara", "Richard", "Susan", "Joseph", "Jessica", "Thomas", "Sarah",
    "Carlos", "Lucia", "Mateo", "Sofia", "Liam", "Emma", "Noah", "Olivia", "Hiroshi", "Yuki",
    "Ahmed", "Fatima", "Lukas", "Mia", "Pierre", "Camille", "Ravi", "Priya",
]  # fmt: skip
LAST_NAMES = [
    "Smith", "Johnson", "Williams", "Brown", "Jones", "Garcia", "Miller", "Davis", "Rodriguez",
    "Martinez", "Hernandez", "Lopez", "Gonzalez", "Wilson", "Anderson", "Taylor", "Moore", "Lee",
    "Martin", "Thompson", "White", "Clark", "Lewis", "Walker", "Müller", "Schmidt", "Dubois",
    "Rossi", "Tanaka", "Sato", "Khan", "Patel", "Silva", "Santos", "Novak", "Kowalski",
]  # fmt: skip
# country -> (weight, cities)
GEOGRAPHY: dict[str, tuple[int, list[str]]] = {
    "United States": (40, ["New York", "Los Angeles", "Chicago", "Houston", "Seattle", "Miami"]),
    "United Kingdom": (12, ["London", "Manchester", "Birmingham", "Leeds"]),
    "Germany": (10, ["Berlin", "Munich", "Hamburg", "Cologne"]),
    "Spain": (8, ["Madrid", "Barcelona", "Valencia", "Seville"]),
    "France": (8, ["Paris", "Lyon", "Marseille"]),
    "Canada": (7, ["Toronto", "Vancouver", "Montreal"]),
    "Argentina": (5, ["Buenos Aires", "Cordoba", "Rosario"]),
    "Japan": (5, ["Tokyo", "Osaka", "Kyoto"]),
    "Australia": (5, ["Sydney", "Melbourne", "Brisbane"]),
}
MONTH_SEASONALITY = {1: 0.8, 2: 0.85, 6: 1.05, 7: 1.05, 11: 1.5, 12: 1.8}
HOUR_WEIGHTS = [1, 1, 1, 1, 1, 1, 2, 3, 4, 5, 6, 6, 7, 6, 6, 6, 6, 7, 9, 10, 10, 8, 5, 2]
CARRIERS = ["UPS", "FedEx", "DHL", "USPS"]


@dataclass(frozen=True)
class Dataset:
    tables: dict[str, list[Row]] = field(default_factory=dict)

    def counts(self) -> dict[str, int]:
        return {name: len(rows) for name, rows in self.tables.items()}

    def fingerprint(self) -> str:
        """SHA-256 over every row; equal fingerprints mean identical data."""
        digest = hashlib.sha256()
        for name, rows in self.tables.items():
            digest.update(name.encode())
            for row in rows:
                digest.update(repr(row).encode())
        return digest.hexdigest()


def money(cents: int) -> Decimal:
    return Decimal(cents).scaleb(-2)


def _pick(rng: random.Random, cum_weights: Sequence[float]) -> int:
    """Index drawn from cumulative weights in O(log n)."""
    return bisect.bisect_right(cum_weights, rng.random() * cum_weights[-1])


def _categories() -> tuple[list[Row], list[tuple[int, str, tuple[int, int], list[str]]]]:
    rows: list[Row] = []
    leaves: list[tuple[int, str, tuple[int, int], list[str]]] = []
    ids = itertools.count(1)
    for department, (price_range, leaf_map) in CATALOG.items():
        dept_id = next(ids)
        rows.append((dept_id, department, None))
        for leaf, nouns in leaf_map.items():
            leaf_id = next(ids)
            rows.append((leaf_id, leaf, dept_id))
            leaves.append((leaf_id, leaf, price_range, nouns))
    return rows, leaves


def generate(seed: int = SEED) -> Dataset:
    rng = random.Random(seed)  # noqa: S311 - reproducible demo data, not security
    category_rows, leaves = _categories()

    # Products: most exist before the period, ~15% launch during it.
    products: list[Row] = []
    product_price: list[int] = []
    product_created: list[datetime] = []
    for product_id in range(1, N_PRODUCTS + 1):
        leaf_id, _, (low, high), nouns = rng.choice(leaves)
        price = int(low * (high / low) ** rng.random())  # log-uniform: many cheap, few pricey
        price = price - price % 100 + 99  # .99 endings
        cost = int(price * rng.uniform(0.35, 0.7))
        if rng.random() < 0.15:
            created = START + timedelta(days=rng.randint(0, 640))
        else:
            created = START - timedelta(days=rng.randint(30, 400))
        name = f"{rng.choice(BRANDS)} {rng.choice(ADJECTIVES)} {rng.choice(nouns)}"
        products.append((
            product_id, f"SKU-{product_id:05d}", name, leaf_id, money(price), money(cost),
            rng.random() > 0.08, created,
        ))  # fmt: skip
        product_price.append(price)
        product_created.append(created)
    # Zipf-like popularity over a shuffled order so popularity is unrelated to id.
    popularity = list(range(N_PRODUCTS))
    rng.shuffle(popularity)
    product_cum = list(itertools.accumulate(1 / (1 + rank) ** 0.8 for rank in popularity))

    # Customers, sorted by signup so "customers who exist on day d" is a prefix.
    countries = list(GEOGRAPHY)
    country_cum = list(itertools.accumulate(GEOGRAPHY[c][0] for c in countries))
    signup_span = (AS_OF.date() - date(2023, 1, 1)).days - 30
    signups = sorted(date(2023, 1, 1) + timedelta(days=rng.randint(0, signup_span))
                     for _ in range(N_CUSTOMERS))  # fmt: skip
    customers: list[Row] = []
    activity: list[float] = []
    for customer_id, signup in enumerate(signups, start=1):
        first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        country = countries[_pick(rng, country_cum)]
        email = f"{first}.{last}{customer_id}@example.com".lower().replace("ü", "u")
        customers.append((
            customer_id, first, last, email, country, rng.choice(GEOGRAPHY[country][1]),
            "business" if rng.random() < 0.12 else "consumer", rng.random() < 0.55, signup,
        ))  # fmt: skip
        activity.append(rng.lognormvariate(0, 1))  # a few customers order a lot
    activity_cum = list(itertools.accumulate(activity))
    signup_ordinals = [s.toordinal() for s in signups]

    # Order days: growth over the period, holiday peaks, busier weekends.
    n_days = (AS_OF.date() - START.date()).days + 1
    days = [START + timedelta(days=i) for i in range(n_days)]
    day_cum = list(itertools.accumulate(
        (1 + 0.6 * i / n_days) * MONTH_SEASONALITY.get(d.month, 1.0)
        * (1.15 if d.weekday() >= 5 else 1.0)
        for i, d in enumerate(days)
    ))  # fmt: skip
    hour_cum = list(itertools.accumulate(HOUR_WEIGHTS))
    order_dates = sorted(
        days[_pick(rng, day_cum)]
        + timedelta(hours=_pick(rng, hour_cum), minutes=rng.randint(0, 59),
                    seconds=rng.randint(0, 59))
        for _ in range(N_ORDERS)
    )  # fmt: skip

    orders: list[Row] = []
    items: list[Row] = []
    payments: list[Row] = []
    shipments: list[Row] = []
    item_ids, payment_ids, shipment_ids = itertools.count(1), itertools.count(1), itertools.count(1)
    for order_id, ordered_at in enumerate(order_dates, start=1):
        eligible = bisect.bisect_right(signup_ordinals, ordered_at.date().toordinal())
        r = rng.random() * activity_cum[eligible - 1]
        customer_id = bisect.bisect_right(activity_cum, r) + 1

        chosen: dict[int, int] = {}  # product index -> quantity
        for _ in range(rng.choices([1, 2, 3, 4, 5], weights=[45, 28, 15, 8, 4])[0]):
            idx = _pick(rng, product_cum)
            if product_created[idx] <= ordered_at and idx not in chosen:
                chosen[idx] = rng.choices([1, 2, 3], weights=[80, 15, 5])[0]
        while not chosen:  # every pick was not launched yet: draw again
            idx = _pick(rng, product_cum)
            if product_created[idx] <= ordered_at:
                chosen[idx] = 1
        subtotal = 0
        for idx, quantity in sorted(chosen.items()):
            items.append((next(item_ids), order_id, idx + 1, quantity, money(product_price[idx])))
            subtotal += product_price[idx] * quantity
        discount = subtotal * rng.choice([5, 10, 15, 20]) // 100 if rng.random() < 0.2 else 0
        shipping = 0 if subtotal >= 5_000 else 599
        total = subtotal - discount + shipping

        age_days = (AS_OF - ordered_at).days
        if age_days < 2:
            status = rng.choices(["pending", "paid"], weights=[40, 60])[0]
        elif age_days < 7:
            status = rng.choices(["paid", "shipped"], weights=[20, 80])[0]
        else:
            status = rng.choices(["delivered", "cancelled", "refunded"], weights=[90, 6, 4])[0]
        orders.append((
            order_id, customer_id, ordered_at, status,
            rng.choices(["web", "mobile", "marketplace"], weights=[55, 35, 10])[0],
            money(subtotal), money(discount), money(shipping), money(total),
        ))  # fmt: skip

        method = rng.choices(["card", "paypal", "bank_transfer", "gift_card"], [60, 25, 10, 5])[0]
        paid_at = ordered_at + timedelta(minutes=rng.randint(1, 30))
        if status == "pending" or rng.random() < 0.05:  # failed attempt (retried unless pending)
            payments.append((next(payment_ids), order_id, method, "failed", money(total),
                             ordered_at + timedelta(seconds=rng.randint(5, 50))))  # fmt: skip
        if status != "pending":
            if status == "cancelled":
                pay_status = "failed" if rng.random() < 0.5 else "refunded"
            else:
                pay_status = "refunded" if status == "refunded" else "succeeded"
            payments.append(
                (next(payment_ids), order_id, method, pay_status, money(total), paid_at)
            )

        if status in ("shipped", "delivered", "refunded"):
            shipped_at = ordered_at + timedelta(hours=rng.randint(12, 48))
            delivered_at = (
                None if status == "shipped" else shipped_at + timedelta(days=rng.randint(1, 5))
            )
            ship_status = {"shipped": "in_transit", "delivered": "delivered"}.get(
                status, "returned"
            )
            shipments.append((next(shipment_ids), order_id, rng.choice(CARRIERS), ship_status,
                              shipped_at, delivered_at))  # fmt: skip

    tokens: list[Row] = [
        (i, rng.randint(1, N_CUSTOMERS), f"{rng.randint(0, 9999):04d}",
         f"tok_{rng.getrandbits(64):016x}")
        for i in range(1, 2_001)
    ]  # fmt: skip
    employees: list[Row] = [
        (i, f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}",
         money(rng.randint(40_000, 180_000) * 100))
        for i in range(1, 26)
    ]  # fmt: skip

    data = Dataset({
        "categories": category_rows, "products": products, "customers": customers,
        "orders": orders, "order_items": items, "payments": payments, "shipments": shipments,
        "payment_tokens": tokens, "internal.employees": employees,
    })  # fmt: skip
    assert data.tables.keys() == COLUMNS.keys()  # noqa: S101 - internal invariant
    return data
