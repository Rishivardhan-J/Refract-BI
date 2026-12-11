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


def _messy(seed: int, n: int, first_id: int) -> pl.DataFrame:
    """Sales as a real-world export: text dates/amounts, inconsistent spellings, duplicates, gaps."""
    rng = random.Random(seed)
    regions = ["North", "South", "East", "West"]
    products = ["Widget", "Gadget", "Gizmo"]
    start = date(2024, 1, 1)
    rows = []
    for i in range(n):
        d = start + timedelta(days=rng.randrange(0, 730))
        region = rng.choice(regions)
        r = rng.random()
        if r < 0.10:
            region = region.upper()
        elif r < 0.18:
            region = f"  {region.lower()} "
        elif r < 0.22:
            region = {"North": "Nrth", "South": "Soutth", "East": "Eest", "West": "Wset"}[region]
        product = rng.choice(products)
        if rng.random() < 0.08:
            product = f"{product} "
        amount = round(rng.uniform(10, 5000), 2)
        rows.append({
            "order_id": first_id + i,
            "order_date": d.strftime("%m/%d/%Y"),
            "region": region,
            "product": product,
            "quantity": None if rng.random() < 0.05 else rng.randint(1, 10),
            "amount": f"${amount:,.2f}",
        })
    for j in rng.sample(range(len(rows)), max(1, n // 50)):  # exact duplicate rows
        rows.append(dict(rows[j]))
    rng.shuffle(rows)
    return pl.DataFrame(rows)


def messy_sales() -> pl.DataFrame:
    return _messy(11, 1500, 1)


def messy_sales_next() -> pl.DataFrame:
    """A later export of the same report: same shape, new rows (used to demo refresh)."""
    return _messy(12, 1800, 5001)


SAMPLES = {"sales": sales, "logistics": logistics, "messy_sales": messy_sales}
