"""Synthetic dirty datasets: seeded error injection into the clean samples, with ground truth.

Each variant is (name, dirty DataFrame, clean DataFrame, issues). `issues` lists what was injected so the
harness can score detection (did the system propose the right fix for the right column?) and fixing (does
applying its proposals restore the clean value?)."""
import random

import polars as pl

from refract.samples import logistics, sales

ID = {"sales": "order_id", "logistics": "shipment_id"}
# injected issue type -> the detector's suggestion kind that counts as finding it
KIND = {"whitespace": "whitespace", "case": "category_variants", "typo": "category_variants",
        "currency_text": "numeric_text", "date_text": "date_text", "duplicates": "duplicates", "nulls": "nulls"}


def _pick(rng: random.Random, n: int, frac: float) -> set[int]:
    return set(rng.sample(range(n), max(1, int(n * frac))))


def _mutate(df: pl.DataFrame, col: str, idx: set[int], fn) -> pl.DataFrame:
    vals = df[col].to_list()
    for i in idx:
        vals[i] = fn(vals[i])
    return df.with_columns(pl.Series(col, vals, dtype=df[col].dtype))


class Builder:
    def __init__(self, base: pl.DataFrame, key: str, seed: int):
        self.clean, self.df, self.key = base, base, key
        self.rng, self.issues = random.Random(seed), []

    def whitespace(self, col, frac=0.1):
        idx = _pick(self.rng, self.df.height, frac)
        self.df = _mutate(self.df, col, idx, lambda v: f"  {v} " if self.rng.random() < 0.5 else f"{v}  ")
        self._add("whitespace", col, idx)
        return self

    def case(self, col, frac=0.08):
        idx = _pick(self.rng, self.df.height, frac)
        self.df = _mutate(self.df, col, idx, lambda v: v.upper() if self.rng.random() < 0.5 else v.lower())
        self._add("case", col, idx)
        return self

    def typo(self, col, frac=0.04):
        idx = _pick(self.rng, self.df.height, frac)

        def drop(v: str) -> str:
            i = self.rng.randrange(1, len(v) - 1)
            return v[:i] + v[i + 1:]
        self.df = _mutate(self.df, col, idx, drop)
        self._add("typo", col, idx)
        return self

    def currency_text(self, col):
        self.df = self.df.with_columns(pl.col(col).map_elements(lambda v: f"${v:,.2f}", return_dtype=pl.String))
        self._add("currency_text", col, set(range(self.df.height)))
        return self

    def date_text(self, col, fmt):
        self.df = self.df.with_columns(pl.col(col).dt.strftime(fmt))
        self._add("date_text", col, set(range(self.df.height)))
        return self

    def nulls(self, col, frac=0.05):
        idx = _pick(self.rng, self.df.height, frac)
        self.df = _mutate(self.df, col, idx, lambda v: None)
        self._add("nulls", col, idx)
        return self

    def duplicates(self, frac=0.03):
        rows = self.df.sample(n=max(1, int(self.df.height * frac)), seed=self.rng.randrange(10**6))
        self.df = pl.concat([self.df, rows]).sample(fraction=1.0, shuffle=True, seed=1)
        self.issues.append({"type": "duplicates", "column": None, "ids": []})
        return self

    def _add(self, typ, col, idx):
        ids = [self.df[self.key][i] for i in sorted(idx)]
        self.issues.append({"type": typ, "column": col, "ids": ids})


def variants(split: str = "dev") -> list[dict]:
    """`dev` = the ten variants the cleaner was built against; `test` = six held-out ones (fresh seeds, different
    columns, formats and mixes), written before they were first run and reserved for milestone reports."""
    if split == "test":
        return _test_variants()
    if split == "all":
        return variants("dev") + _test_variants()
    s, lg = sales(), logistics()
    out = [
        Builder(s, "order_id", 1).whitespace("region").whitespace("product"),
        Builder(s, "order_id", 2).case("region").typo("product"),
        Builder(s, "order_id", 3).currency_text("amount"),
        Builder(s, "order_id", 4).date_text("order_date", "%m/%d/%Y"),
        Builder(s, "order_id", 5).date_text("order_date", "%d-%b-%Y").whitespace("region"),
        Builder(s, "order_id", 6).nulls("quantity").duplicates(),
        Builder(lg, "shipment_id", 7).case("carrier").whitespace("status").date_text("ship_date", "%Y/%m/%d")
            .currency_text("cost"),
        Builder(lg, "shipment_id", 8).nulls("weight_kg").typo("carrier").duplicates(),
        Builder(s, "order_id", 9),   # controls: nothing injected, nothing should be proposed
        Builder(lg, "shipment_id", 10),
    ]
    names = ["sales_whitespace", "sales_case_typo", "sales_currency", "sales_dates_us", "sales_dates_dmy_ws",
             "sales_dupes_nulls", "logistics_mixed", "logistics_dupes_nulls_typo", "control_sales", "control_logistics"]
    return [{"name": n, "key": b.key, "dirty": b.df, "clean": b.clean, "issues": b.issues}
            for n, b in zip(names, out, strict=True)]


def _test_variants() -> list[dict]:
    s, lg = sales(), logistics()
    out = [
        Builder(s, "order_id", 21).whitespace("product", 0.15).case("region", 0.12),
        Builder(s, "order_id", 22).date_text("order_date", "%d.%m.%Y").currency_text("amount"),
        Builder(s, "order_id", 23).date_text("order_date", "%b %d, %Y").typo("region", 0.05).nulls("amount", 0.04),
        Builder(lg, "shipment_id", 24).currency_text("cost").whitespace("carrier", 0.2).duplicates(0.05),
        Builder(s, "order_id", 25),  # controls
        Builder(lg, "shipment_id", 26),
    ]
    names = ["t_sales_ws_case", "t_sales_dotdates_currency", "t_sales_longdates_typo_nulls",
             "t_logistics_currency_ws_dupes", "t_control_sales", "t_control_logistics"]
    return [{"name": n, "key": b.key, "dirty": b.df, "clean": b.clean, "issues": b.issues}
            for n, b in zip(names, out, strict=True)]
