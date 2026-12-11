"""Synthetic datasets with a planted cause for a change, for scoring driver analysis.

Each case is 24 months of orders (region x channel x segment x product) with one deliberate shock in the last complete
month: a 1-level shock (one segment), a 2-level shock (a segment inside a segment), a control with no shock (noise
only) and a partial-month control (data ends mid-month with a fake "crash" that must be ignored)."""
import random
from dataclasses import dataclass, field
from datetime import date, timedelta

import polars as pl

DIMS = {"region": ["North", "South", "East", "West"], "channel": ["Online", "Retail", "Partner"],
        "segment": ["Enterprise", "SMB", "Consumer"], "product": ["Widget", "Gadget", "Gizmo", "Doohickey"]}
N_CASES = 40
SPLIT_TEST_EVERY = 10  # cases 3, 6, ... go to the held-out split (about 30%)


@dataclass
class Case:
    id: str
    split: str
    kind: str  # shock1 | shock2 | control | partial
    metric: str  # total_amount | avg_amount | row_count
    direction: str  # up | down | none
    planted: list[tuple[str, str]] = field(default_factory=list)
    df: pl.DataFrame | None = None
    last_complete: str = ""  # label of the month that must be the current period
    effect: float = 0.0  # planted change as a share of the previous month's total (0 for controls)

    @property
    def detectable(self) -> bool:
        """Shocks below this size sit inside normal month-to-month noise (about 8% here): saying "routine" is then the right answer."""
        return self.effect >= 0.15


def _month_label(y: int, m: int) -> str:
    return date(y, m, 1).strftime("%b %Y")


def make_case(i: int) -> Case:
    rng = random.Random(1000 + i)
    kind = ["shock1", "shock2", "shock1", "shock2", "control", "shock2", "shock1", "partial", "shock2", "shock1"][i % 10]
    metric = ["total_amount", "avg_amount", "row_count"][i % 3]
    direction = "none" if kind in ("control", "partial") else rng.choice(["down", "down", "up"])
    planted: list[tuple[str, str]] = []
    if kind.startswith("shock"):
        ds = rng.sample(list(DIMS), 1 if kind == "shock1" else 2)
        planted = [(d, rng.choice(DIMS[d])) for d in ds]
    factor = rng.uniform(0.0, 0.1) if direction == "down" else rng.uniform(4.0, 6.0)
    last_y, last_m = 2025, 12
    end = date(2025, 12, 31)
    if kind == "partial":
        end = date(2025, 12, 14)  # December is partial
    start = date(2024, 1, 1)
    span = (end - start).days + 1
    rows = []
    for _ in range(16000):
        d = start + timedelta(days=rng.randrange(span))
        r = {k: rng.choice(v) for k, v in DIMS.items()}
        amount = round(rng.uniform(20, 400) * (1.4 if r["segment"] == "Enterprise" else 1.0), 2)
        hit = planted and all(r[k] == v for k, v in planted) and (d.year, d.month) == (last_y, last_m)
        if hit:
            if metric == "row_count":
                if direction == "down" and rng.random() < 0.95:
                    continue
                if direction == "up":
                    rows.append({"order_date": d, **r, "amount": amount})
            else:
                amount = round(amount * factor, 2)
        rows.append({"order_date": d, **r, "amount": amount})
    df = pl.DataFrame(rows).sort("order_date")
    if kind == "partial":  # fake crash: the partial month has few days, so its totals look tiny
        df = df.filter((pl.col("order_date") < date(2025, 12, 1)) | (pl.col("order_date") <= date(2025, 12, 14)))
    effect = 0.0
    if planted:
        prev = df.filter((pl.col("order_date") >= date(2025, 11, 1)) & (pl.col("order_date") < date(2025, 12, 1)))
        seg = prev
        for k, v in planted:
            seg = seg.filter(pl.col(k) == v)
        share = seg["amount"].sum() / prev["amount"].sum() if metric != "row_count" else seg.height / prev.height
        effect = share * (0.95 if metric == "row_count" and direction == "down" else (1 - factor) if direction == "down" else (factor - 1) if metric != "row_count" else 1.0)
        effect = abs(effect)
    label = _month_label(2025, 12) if kind != "partial" else _month_label(2025, 11)
    return Case(id=f"w{i:03d}", split="test" if i % SPLIT_TEST_EVERY in (3, 6, 9) else "dev", kind=kind, metric=metric,
                direction=direction, planted=planted, df=df, last_complete=label, effect=round(effect, 3))


def cases() -> list[Case]:
    return [make_case(i) for i in range(N_CASES)]
