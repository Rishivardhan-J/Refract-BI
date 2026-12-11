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


def logistics() -> pl.DataFrame:
    rng = random.Random(7)
    carriers = ["FastShip", "BlueLine", "OceanX", "SkyHaul"]
    origins = ["Northeast", "Southeast", "Midwest", "West", "Southwest"]
    statuses = ["Delivered", "Delivered", "Delivered", "In Transit", "Delayed", "Returned"]
    start = date(2024, 1, 1)
    rows = []
    for i in range(1500):
        status = rng.choice(statuses)
        rows.append({
            "shipment_id": i + 1,
            "ship_date": start + timedelta(days=rng.randrange(0, 730)),
            "carrier": rng.choice(carriers),
            "origin_region": rng.choice(origins),
            "status": status,
            "weight_kg": round(rng.uniform(1, 400), 1),
            "distance_km": rng.randint(50, 4000),
            "cost": round(rng.uniform(20, 1800), 2),
            "delay_days": rng.randint(1, 12) if status == "Delayed" else 0,
        })
    return pl.DataFrame(rows)


SAMPLES = {"sales": sales, "logistics": logistics}
