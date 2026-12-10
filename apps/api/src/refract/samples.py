"""Deterministic sample datasets (used by evals and the zero-friction demo)."""
import random
from datetime import date, timedelta

import polars as pl


def sales() -> pl.DataFrame:
    rng = random.Random(42)
    regions = ["North", "South", "East", "West"]
    products = ["Widget", "Gadget", "Gizmo"]
    start = date(2024, 1, 1)
    rows = []
    for i in range(2000):
        d = start + timedelta(days=rng.randrange(0, 730))
        rows.append({
            "order_id": i + 1,
            "order_date": d,
            "region": rng.choice(regions),
            "product": rng.choice(products),
            "quantity": rng.randint(1, 10),
            "amount": round(rng.uniform(10, 500), 2),
        })
    return pl.DataFrame(rows)


SAMPLES = {"sales": sales}
