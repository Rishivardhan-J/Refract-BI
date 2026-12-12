"""Deterministic issue detection. Produces typed ops (never SQL) plus info-only findings."""
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from ..duck import locked_connection
from ..profile import DatasetProfile
from .ops import (
    DATE_FORMATS,
    CastNumeric,
    Dedupe,
    FillNull,
    MapValues,
    ParseDate,
    Trim,
    _Op,
    lit,
    q,
)

Kind = Literal["whitespace", "date_text", "numeric_text", "category_variants", "duplicates", "nulls"]
ORDER = {"whitespace": 0, "category_variants": 1, "date_text": 2, "numeric_text": 2, "nulls": 3, "duplicates": 4}
ID_LIKE = re.compile(r"(^|_)(id|zip|zipcode|postal|phone|code|sku|ssn|number)$")
MAX_CATEGORIES = 300


class Suggestion(BaseModel):
    op: dict
    kind: Kind
    rationale: str
    safe: bool  # deterministic, lossless and unambiguous: eligible for "approve all safe"


class Finding(BaseModel):
    kind: Literal["outliers"]
    column: str
    detail: str
    count: int


class Detection(BaseModel):
    suggestions: list[Suggestion] = []
    findings: list[Finding] = []


def _sug(op: _Op, kind: Kind, why: str, safe: bool) -> Suggestion:
    return Suggestion(op=op.model_dump(), kind=kind, rationale=why, safe=safe)


def _normalise(v: str) -> str:
    return re.sub(r"\s+", " ", v.strip())


def _lev(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def category_mapping(counts: dict[str, int]) -> tuple[dict[str, str], bool]:
    """Map minority spellings to the dominant one. Returns (mapping, lossless) where lossless means
    only case/spacing differences were merged (no fuzzy typo matches)."""
    groups: dict[str, dict[str, int]] = {}
    for v, n in counts.items():
        groups.setdefault(_normalise(v).lower(), {})[v] = n
    mapping: dict[str, str] = {}
    canon: dict[str, tuple[str, int]] = {}  # normalised key -> (best spelling, group total)
    for key, variants in groups.items():
        best = max(variants.items(), key=lambda kv: (kv[1], kv[0]))[0]
        canon[key] = (best, sum(variants.values()))
        for v in variants:
            if v != best:
                mapping[v] = best
    lossless = True
    keys = sorted(canon, key=lambda k: -canon[k][1])
    for i, k in enumerate(keys):  # fuzzy: a rare spelling close to a much more common one is a typo
        near: list[tuple[int, str]] = []
        for major in keys[:i]:
            m = min(len(k), len(major))
            tol = 2 if m >= 7 else 1 if m >= 4 else 0
            d = _lev(k, major)
            if tol and canon[major][1] >= 5 * canon[k][1] and d <= tol:
                near.append((d, major))
        near.sort()
        # merge only when exactly one nearest candidate exists: a tie (Eest: East or West?) stays untouched
        if near and (len(near) == 1 or near[0][0] < near[1][0]):
            for v in groups[k]:
                mapping[v] = canon[near[0][1]][0]
            lossless = False
    # resolve chains created by merging a group whose canonical was itself mapped
    for v in list(mapping):
        seen = {v}
        while mapping[v] in mapping and mapping[v] not in seen:
            seen.add(mapping[v])
            mapping[v] = mapping[mapping[v]]
    return {a: b for a, b in mapping.items() if a != b}, lossless


def detect(path: Path, profile: DatasetProfile) -> Detection:
    con = locked_connection([path])
    out, findings = [], []
    try:
        con.execute(f"CREATE VIEW src AS SELECT * FROM read_parquet({lit(str(path))})")
        rows = profile.row_count
        for c in profile.columns:
            col, name = q(c.name), c.name
            nonnull = rows - c.null_count
            if nonnull <= 0:
                continue
            handled = False
            if c.dtype.upper().startswith("VARCHAR"):
                # ---- dates stored as text
                counts = {}
                for f in DATE_FORMATS:
                    counts[f] = con.execute(
                        f"SELECT COUNT(TRY_STRPTIME(TRIM({col}), {lit(f)})) FROM src").fetchone()[0]
                best = max(counts, key=lambda f: (counts[f], -DATE_FORMATS.index(f)))
                if counts[best] >= 0.9 * nonnull:
                    tied = [f for f in counts if f != best and counts[f] == counts[best]]
                    lost = nonnull - counts[best]
                    why = f"{counts[best]:,} of {nonnull:,} values in '{name}' look like dates ({best})."
                    if tied:
                        why += f" Day/month order is ambiguous ({tied[0]} fits equally well): check before approving."
                    if lost:
                        why += f" {lost:,} values don't match and would become empty."
                    out.append(_sug(ParseDate(column=name, formats=[best]), "date_text", why, not tied and not lost))
                    handled = True
                # ---- numbers stored as text
                if not handled:
                    ok, lead0 = con.execute(
                        f"SELECT COUNT(TRY_CAST(REGEXP_REPLACE({col}, '[$,€£\\s]', '', 'g') AS DOUBLE)), "
                        f"COUNT(*) FILTER (WHERE REGEXP_MATCHES(TRIM({col}), '^0[0-9]')) FROM src").fetchone()
                    if ok >= 0.9 * nonnull:
                        lost = nonnull - ok
                        risky = lead0 > 0 or bool(ID_LIKE.search(name)) or c.looks_like_id
                        why = f"{ok:,} of {nonnull:,} values in '{name}' are numbers written as text (symbols/commas)."
                        if lost:
                            why += f" {lost:,} values can't be read and would become empty."
                        if risky:
                            why += " It may be an identifier: converting could drop leading zeros."
                        out.append(_sug(CastNumeric(column=name), "numeric_text", why, not lost and not risky))
                        handled = True
                # ---- stray whitespace
                if not handled:
                    n = con.execute(
                        f"SELECT COUNT(*) FROM src WHERE {col} IS NOT NULL AND "
                        f"{col} <> REGEXP_REPLACE(TRIM({col}), '\\s+', ' ', 'g')").fetchone()[0]
                    if n:
                        out.append(_sug(Trim(column=name), "whitespace",
                                        f"{n:,} values in '{name}' have leading, trailing or doubled spaces.", True))
                # ---- inconsistent spellings
                if not handled and c.distinct_count <= MAX_CATEGORIES and c.kind in ("categorical", "text"):
                    cnt = {r[0]: r[1] for r in con.execute(
                        f"SELECT REGEXP_REPLACE(TRIM({col}), '\\s+', ' ', 'g') v, COUNT(*) FROM src "
                        f"WHERE {col} IS NOT NULL GROUP BY 1").fetchall()}
                    mapping, lossless = category_mapping(cnt)
                    if mapping:
                        kinds = "capitalisation" if lossless else "capitalisation and likely typos"
                        out.append(_sug(MapValues(column=name, mapping=mapping), "category_variants",
                                        f"'{name}' has {len(mapping)} spelling variants that differ only by {kinds}.",
                                        lossless))
                        handled = True
            # ---- missing values (typed columns only; text that gets converted is skipped above)
            if not handled and c.null_count and not c.looks_like_id and c.null_count <= 0.3 * rows:
                if c.kind == "numeric":
                    out.append(_sug(FillNull(column=name, strategy="median"), "nulls",
                                    f"{c.null_count:,} empty cells in '{name}'. Median fill keeps totals plausible but is an estimate.", False))
                elif c.kind == "categorical" and c.dtype.upper().startswith("VARCHAR"):
                    out.append(_sug(FillNull(column=name, strategy="value", value="Unknown"), "nulls",
                                    f"{c.null_count:,} empty cells in '{name}'; label them 'Unknown'.", False))
            # ---- outliers (info only: Refract never silently edits measurements)
            if c.kind == "numeric" and not c.looks_like_id and c.dtype.upper().startswith(
                    ("INT", "BIGINT", "DOUBLE", "FLOAT", "DECIMAL")) and nonnull >= 20:
                q1, q3 = con.execute(f"SELECT QUANTILE_CONT({col}, 0.25), QUANTILE_CONT({col}, 0.75) FROM src").fetchone()
                iqr = (q3 or 0) - (q1 or 0)
                if iqr > 0:
                    lo, hi = q1 - 3 * iqr, q3 + 3 * iqr
                    n = con.execute(f"SELECT COUNT(*) FROM src WHERE {col} < {lo} OR {col} > {hi}").fetchone()[0]
                    if n:
                        findings.append(Finding(kind="outliers", column=name, count=n,
                                                detail=f"{n:,} values in '{name}' are far outside the usual range ({lo:,.1f} to {hi:,.1f}). Left unchanged: review manually."))
        if profile.duplicate_rows:
            out.append(_sug(Dedupe(), "duplicates",
                            f"{profile.duplicate_rows:,} rows are exact copies of another row.", True))
    finally:
        con.close()
    out.sort(key=lambda s: ORDER[s.kind])
    return Detection(suggestions=out, findings=findings)
