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


def retail() -> pl.DataFrame:
    """Orders with a planted story for the "Why?" demo: in November 2025 (the last complete month) West / Enterprise
    orders collapse while everything else stays flat; December 2025 is only partly present, so its total looks like a
    crash (it is not)."""
    rng = random.Random(2040)
    regions = ["North", "South", "East", "West"]
    channels = ["Online", "Retail", "Partner"]
    segments, seg_w = ["Enterprise", "SMB", "Consumer"], [0.40, 0.40, 0.20]
    products = ["Widget", "Gadget", "Gizmo", "Doohickey"]
    amount_range = {"Enterprise": (200, 900), "SMB": (60, 260), "Consumer": (15, 120)}
    start, end = date(2024, 1, 1), date(2025, 12, 12)
    span = (end - start).days + 1
    rows = []
    for i in range(12000):
        d = start + timedelta(days=rng.randrange(span))
        region = rng.choice(regions)
        segment = rng.choices(segments, seg_w)[0]
        if region == "West" and segment == "Enterprise" and (d.year, d.month) == (2025, 11) and rng.random() < 0.8:
            continue  # the planted drop
        lo, hi = amount_range[segment]
        rows.append({
            "order_id": len(rows) + 1, "order_date": d, "region": region, "channel": rng.choice(channels),
            "segment": segment, "product": rng.choice(products), "quantity": rng.randint(1, 8),
            "amount": round(rng.uniform(lo, hi), 2),
        })
    rows.sort(key=lambda r: r["order_date"])
    for n, r in enumerate(rows, 1):
        r["order_id"] = n
    return pl.DataFrame(rows)


def subscriptions() -> pl.DataFrame:
    """A SaaS customer list with personal-looking columns (name, email, phone) so the Personal-data panel has something to
    show. Planted story: churn in Germany jumps in the last complete month (November 2025); December 2025 is partial."""
    rng = random.Random(515)
    firsts = ["Ava", "Liam", "Noah", "Mia", "Zoe", "Ethan", "Ivy", "Leo", "Maya", "Omar", "Priya", "Sven", "Lena", "Hugo",
              "Aiko", "Diego", "Nora", "Ravi", "Tess", "Yara"]
    lasts = ["Nguyen", "Garcia", "Muller", "Smith", "Khan", "Rossi", "Silva", "Kim", "Novak", "Haddad", "Larsen", "Costa",
             "Ito", "Brown", "Patel", "Weber"]
    countries, c_w = ["United States", "Germany", "United Kingdom", "India", "Brazil"], [0.34, 0.2, 0.18, 0.16, 0.12]
    plans = {"Starter": (19, 1), "Pro": (79, 5), "Business": (249, 20)}
    start, end = date(2024, 1, 1), date(2025, 12, 12)
    span = (end - start).days + 1
    rows = []
    for i in range(3000):
        f, l = rng.choice(firsts), rng.choice(lasts)
        plan = rng.choices(list(plans), [0.5, 0.35, 0.15])[0]
        price, seats = plans[plan]
        signup = start + timedelta(days=rng.randrange(span))
        country = rng.choices(countries, c_w)[0]
        billing = rng.choices(["Monthly", "Annual"], [0.65, 0.35])[0]
        status = "Active"
        if (end - signup).days < 14:
            status = "Trial"
        elif rng.random() < 0.18:
            status = "Churned"
        rows.append({
            "account_id": 1000 + i, "customer_name": f"{f} {l}", "contact_email": f"{f}.{l}{i}@example.com".lower(),
            "phone": f"+1-555-{rng.randint(100, 999)}-{rng.randint(1000, 9999)}", "signup_date": signup,
            "plan": plan, "billing": billing, "country": country, "mrr": round(price * rng.uniform(0.9, 1.1), 2),
            "seats": max(1, seats + rng.randint(-1, 3)), "status": status,
        })
    # planted: German accounts that signed up in Nov 2025 mostly churn
    for r in rows:
        if r["country"] == "Germany" and (r["signup_date"].year, r["signup_date"].month) == (2025, 11) and r["status"] == "Active" and rng.random() < 0.7:
            r["status"] = "Churned"
    rows.sort(key=lambda r: r["signup_date"])
    return pl.DataFrame(rows)


SAMPLES = {"sales": sales, "logistics": logistics, "retail": retail, "messy_sales": messy_sales, "subscriptions": subscriptions}

# What the first screen shows for each sample. `best_for` is one line on what to try.
SAMPLE_INFO: dict[str, dict[str, str]] = {
    "retail": {"title": "Retail orders", "description": "Two years of orders across regions, channels and customer segments.",
               "best_for": "Ask \u201cWhy did total amount drop?\u201d: a planted story is waiting."},
    "sales": {"title": "Sales", "description": "Simple order lines by region and product.",
              "best_for": "Your first questions, charts and a dashboard."},
    "logistics": {"title": "Logistics", "description": "Shipments with carriers, delays, weight and cost.",
                  "best_for": "Averages, delays by carrier, and an ambiguous question to see Refract ask back."},
    "messy_sales": {"title": "Messy sales export", "description": "A real-world style export: text dates and amounts, "
                    "inconsistent spellings, duplicates and gaps.", "best_for": "The Clean tab: review fixes, then ask."},
    "subscriptions": {"title": "SaaS subscriptions", "description": "Customer accounts with plans, MRR and status, including "
                      "names, emails and phone numbers.", "best_for": "See how personal data is flagged and kept from the AI."},
}
