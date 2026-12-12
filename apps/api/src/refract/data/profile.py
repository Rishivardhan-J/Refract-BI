"""Deterministic column profiling with DuckDB. The LLM only ever sees this, never raw rows."""
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from . import pii as pii_mod
from .duck import locked_connection, quote_literal

Kind = Literal["numeric", "temporal", "boolean", "categorical", "text"]
NUMERIC = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UBIGINT", "UINTEGER",
           "USMALLINT", "UTINYINT", "FLOAT", "DOUBLE", "DECIMAL", "UHUGEINT")


class ColumnProfile(BaseModel):
    name: str
    dtype: str
    kind: Kind
    null_count: int
    distinct_count: int
    min: Any = None
    max: Any = None
    mean: float | None = None
    top_values: list[Any] = []
    looks_like_id: bool = False
    suggestion: str | None = None  # e.g. text column that parses as dates (used by P3 cleaning)
    pii: str | None = None  # personal-data kind (email, phone, name, ...) from data/pii.py; None = not flagged


class DatasetProfile(BaseModel):
    row_count: int
    duplicate_rows: int
    columns: list[ColumnProfile]
    sample_rows: list[dict[str, Any]]


def _q(c: str) -> str:
    return '"' + c.replace('"', '""') + '"'


def _kind(dtype: str, distinct: int, rows: int) -> Kind:
    d = dtype.upper()
    if d == "BOOLEAN":
        return "boolean"
    if d.startswith(("DATE", "TIMESTAMP")):
        return "temporal"
    if d.startswith(NUMERIC):
        return "numeric"
    if distinct <= max(50, rows * 0.05):
        return "categorical"
    return "text"


def _jsonable(v: Any) -> Any:
    if v is None or isinstance(v, (int, float, str, bool)):
        return v
    return str(v)


def profile_parquet(path: Path, sample_n: int = 5) -> DatasetProfile:
    con = locked_connection([path])
    try:
        src = f"read_parquet({quote_literal(str(path))})"
        rows = con.execute(f"SELECT COUNT(*) FROM {src}").fetchone()[0]
        dups = rows - con.execute(f"SELECT COUNT(*) FROM (SELECT DISTINCT * FROM {src})").fetchone()[0]
        desc = con.execute(f"DESCRIBE SELECT * FROM {src}").fetchall()
        cols: list[ColumnProfile] = []
        for name, dtype, *_ in desc:
            q = _q(name)
            nulls, distinct, mn, mx = con.execute(
                f"SELECT COUNT(*) - COUNT({q}), COUNT(DISTINCT {q}), MIN({q}), MAX({q}) FROM {src}"
            ).fetchone()
            kind = _kind(dtype, distinct, rows)
            mean = None
            if kind == "numeric":
                mean = con.execute(f"SELECT AVG({q}::DOUBLE) FROM {src}").fetchone()[0]
            top: list[Any] = []
            if kind in ("categorical", "boolean"):
                top = [
                    _jsonable(r[0])
                    for r in con.execute(
                        f"SELECT {q} FROM {src} WHERE {q} IS NOT NULL "
                        f"GROUP BY 1 ORDER BY COUNT(*) DESC, 1 LIMIT 8"
                    ).fetchall()
                ]
            suggestion = None
            if dtype.upper() == "VARCHAR" and rows:
                parsed = con.execute(
                    f"SELECT COUNT(TRY_CAST({q} AS DATE)) FROM {src} WHERE {q} IS NOT NULL"
                ).fetchone()[0]
                if parsed and parsed >= 0.9 * (rows - nulls):
                    suggestion = "date_text"
                else:
                    cur = con.execute(
                        f"SELECT COUNT(TRY_CAST(REGEXP_REPLACE({q}, '[$,€£\\s]', '', 'g') AS DOUBLE)) "
                        f"FROM {src} WHERE {q} IS NOT NULL"
                    ).fetchone()[0]
                    if cur and cur >= 0.9 * (rows - nulls):
                        suggestion = "numeric_text"
            is_id = (
                (name.endswith("_id") or name == "id")
                and distinct >= 0.95 * max(rows - nulls, 1)
            ) or (kind == "numeric" and dtype.upper().startswith(("INT", "BIGINT", "UBIGINT"))
                  and distinct == rows and name.endswith("id"))
            pii_kind = None
            if kind in ("categorical", "text", "numeric") or dtype.upper() == "VARCHAR":
                sample = [r[0] for r in con.execute(
                    f"SELECT DISTINCT {q}::VARCHAR FROM {src} WHERE {q} IS NOT NULL LIMIT 200").fetchall()]
                pii_kind = pii_mod.classify(name, sample if dtype.upper() == "VARCHAR" else [])
            cols.append(ColumnProfile(
                name=name, dtype=dtype, kind=kind, null_count=nulls, distinct_count=distinct,
                min=_jsonable(mn), max=_jsonable(mx), mean=mean, top_values=top,
                looks_like_id=is_id, suggestion=suggestion, pii=pii_kind,
            ))
        cur = con.execute(f"SELECT * FROM {src} LIMIT {sample_n}")
        names = [d[0] for d in cur.description]
        sample = [{n: _jsonable(v) for n, v in zip(names, r)} for r in cur.fetchall()]
        return DatasetProfile(row_count=rows, duplicate_rows=dups, columns=cols, sample_rows=sample)
    finally:
        con.close()
