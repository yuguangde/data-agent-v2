"""Generate the sample CSV used by the pandas / CSV flow.

Writes ``data/uploads/sales.csv`` with a ``month`` column so "monthly totals"
questions work out of the box.

Run from anywhere:  python scripts/seed_csvs.py
"""

from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = REPO_ROOT / "data" / "uploads" / "sales.csv"

REGIONS = ["North", "South", "East", "West"]
CATEGORIES = ["Electronics", "Clothing", "Home", "Books", "Toys"]
PRODUCTS = {
    "Electronics": ["Headphones", "Smart Watch", "Speaker"],
    "Clothing": ["T-Shirt", "Jacket", "Shoes"],
    "Home": ["Mug", "Lamp", "Blanket"],
    "Books": ["Novel", "Cookbook", "Anthology"],
    "Toys": ["Blocks", "Puzzle", "Car"],
}


def main() -> None:
    CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(7)
    start = date(2024, 1, 1)

    rows = []
    for _ in range(180):
        d = start + timedelta(days=rng.randint(0, 364))
        category = rng.choice(CATEGORIES)
        product = rng.choice(PRODUCTS[category])
        region = rng.choice(REGIONS)
        units = rng.randint(1, 20)
        unit_price = round(rng.uniform(10, 150), 2)
        revenue = round(units * unit_price, 2)
        rows.append(
            {
                "date": d.isoformat(),
                "month": d.strftime("%Y-%m"),
                "region": region,
                "category": category,
                "product": product,
                "units": units,
                "unit_price": unit_price,
                "revenue": revenue,
            }
        )

    rows.sort(key=lambda r: r["date"])
    fieldnames = [
        "date",
        "month",
        "region",
        "category",
        "product",
        "units",
        "unit_price",
        "revenue",
    ]
    with CSV_PATH.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    total = sum(r["revenue"] for r in rows)
    print(f"Wrote {len(rows)} rows to {CSV_PATH}")
    print(f"  total revenue across all rows: ${total:,.2f}")


if __name__ == "__main__":
    main()
