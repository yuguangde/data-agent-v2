"""Create and populate the sample SQLite database (customers/orders/products).

Run from anywhere:  python scripts/seed_db.py
"""

from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = REPO_ROOT / "data" / "sample.db"

CATEGORIES = {
    "Electronics": 120.0,
    "Clothing": 45.0,
    "Home": 70.0,
    "Books": 18.0,
    "Toys": 32.0,
}

PRODUCT_PREFIX = {
    "Electronics": ["Wireless Headphones", "Smart Watch", "Bluetooth Speaker", "Laptop Stand"],
    "Clothing": ["Cotton T-Shirt", "Denim Jacket", "Running Shoes", "Wool Scarf"],
    "Home": ["Ceramic Mug", "Throw Blanket", "Table Lamp", "Storage Basket"],
    "Books": ["Mystery Novel", "Cookbook", "Sci-Fi Anthology", "History Hardcover"],
    "Toys": ["Building Blocks", "Puzzle 1000pc", "Remote Car", "Plush Bear"],
}

COUNTRIES = ["USA", "Canada", "UK", "Germany", "France", "Japan", "Australia"]
FIRST = ["Alice", "Bob", "Cara", "Dan", "Eva", "Finn", "Grace", "Hiro", "Ines", "Jack"]
LAST = ["Smith", "Jones", "Lee", "Patel", "Garcia", "Muller", "Tanaka", "Brown", "Kim", "Novak"]


def build_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        DROP TABLE IF EXISTS orders;
        DROP TABLE IF EXISTS products;
        DROP TABLE IF EXISTS customers;

        CREATE TABLE customers (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            country TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE products (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            unit_price REAL NOT NULL
        );

        CREATE TABLE orders (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL,
            order_date TEXT NOT NULL,
            FOREIGN KEY (customer_id) REFERENCES customers(id),
            FOREIGN KEY (product_id) REFERENCES products(id)
        );
        """
    )


def seed(conn: sqlite3.Connection, rng: random.Random) -> None:
    start = date(2024, 1, 1)

    customers = []
    for cid in range(1, 51):
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        email = f"user{cid:03d}@example.com"
        country = rng.choice(COUNTRIES)
        created = start + timedelta(days=rng.randint(0, 365))
        customers.append((cid, name, email, country, created.isoformat()))
    conn.executemany("INSERT INTO customers VALUES (?,?,?,?,?)", customers)

    products = []
    pid = 1
    for category, base in CATEGORIES.items():
        for i in range(10):  # 10 products per category -> 50 products
            prefix = PRODUCT_PREFIX[category][i % len(PRODUCT_PREFIX[category])]
            name = f"{prefix} {i + 1}"
            price = round(base * rng.uniform(0.7, 1.4), 2)
            products.append((pid, name, category, price))
            pid += 1
    conn.executemany("INSERT INTO products VALUES (?,?,?,?)", products)

    orders = []
    for oid in range(1, 51):
        customer_id = rng.randint(1, 50)
        product_id = rng.randint(1, 50)
        quantity = rng.randint(1, 8)
        order_date = start + timedelta(days=rng.randint(0, 364))
        orders.append((oid, customer_id, product_id, quantity, order_date.isoformat()))
    conn.executemany("INSERT INTO orders VALUES (?,?,?,?,?)", orders)


def main() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    if DB_PATH.exists():
        DB_PATH.unlink()

    rng = random.Random(42)
    conn = sqlite3.connect(DB_PATH)
    try:
        build_schema(conn)
        seed(conn, rng)
        conn.commit()

        counts = {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("customers", "products", "orders")
        }
        top = conn.execute(
            """
            SELECT p.category, ROUND(SUM(o.quantity * p.unit_price), 2) AS revenue
            FROM orders o JOIN products p ON p.id = o.product_id
            GROUP BY p.category ORDER BY revenue DESC LIMIT 1
            """
        ).fetchone()
    finally:
        conn.close()

    print(f"Seeded {DB_PATH}")
    print("  rows:", counts)
    print(f"  top category by revenue: {top[0]} (${top[1]:,.2f})")


if __name__ == "__main__":
    main()
