"""Suggested questions from the profile and semantic layer. Deterministic; a few cheap sandboxed queries at most.

Every suggestion is phrased so the keyword interpreter answers it directly (tests enforce that on every sample), so
a suggestion chip never leads to a dead end or a clarification."""
import logging
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from ..data.profile import DatasetProfile
from ..data.semantic import Metric, SemanticLayer
from ..sandbox.executor import run_query
from ..spec import QueryIR
from .drivers import WhyError, analyse, parse_date

log = logging.getLogger(__name__)
Kind = Literal["headline", "trend", "breakdown", "top", "compare", "why"]
MAX = 6
WHY_THRESHOLD = 0.10


class Suggestion(BaseModel):
    question: str
    kind: Kind
    reason: str


def _primary_metric(layer: SemanticLayer) -> Metric:
    sums = [m for m in layer.metrics if m.agg == "sum"]
    pref = next((m for m in sums if any(s in ("revenue",) for s in m.synonyms)), None)
    return pref or (sums[0] if sums else layer.metrics[0])


def _span_days(layer: SemanticLayer, path: Path) -> tuple[int, str] | None:
    col = layer.time_column
    if not col:
        return None
    q, t = '"' + col.replace('"', '""') + '"', '"' + layer.table.replace('"', '""') + '"'
    try:
        lo, hi = run_query(f"SELECT CAST(MIN({q}) AS VARCHAR), CAST(MAX({q}) AS VARCHAR) FROM {t}",
                           {layer.table: path}).rows[0]
        a, b = parse_date(lo), parse_date(hi)
    except Exception:
        return None
    days = (b - a).days + 1
    return days, ("week" if days <= 120 else "month" if days <= 1500 else "quarter" if days <= 3000 else "year")


def _label(m: Metric) -> str:
    return m.label[0].upper() + m.label[1:]


def suggest(layer: SemanticLayer, profile: DatasetProfile, path: Path) -> list[Suggestion]:
    m = _primary_metric(layer)
    lab = _label(m)
    out: list[Suggestion] = [Suggestion(question=f"What is the {m.label.lower()}?", kind="headline",
                                        reason="The headline number.")]
    span = _span_days(layer, path)
    if span:
        out.append(Suggestion(question=f"{lab} by {span[1]}", kind="trend",
                              reason=f"How it moves over {span[0]} days of data."))
    prof = {c.name: c for c in profile.columns}
    cats = [d for d in layer.dimensions if d.kind != "temporal" and d.name in prof]
    small = sorted((d for d in cats if 2 <= prof[d.name].distinct_count <= 12),
                   key=lambda d: -prof[d.name].distinct_count)
    for d in small[:2]:
        out.append(Suggestion(question=f"{lab} by {d.label}", kind="breakdown",
                              reason=f"{prof[d.name].distinct_count} {d.label} values to compare."))
    big = [d for d in cats if prof[d.name].distinct_count > 12]
    if big:
        d = max(big, key=lambda x: prof[x.name].distinct_count)
        out.append(Suggestion(question=f"Top 5 {d.label} by {m.label.lower()}", kind="top",
                              reason=f"{prof[d.name].distinct_count} {d.label} values: see the biggest."))
    other = next((x for x in layer.metrics if x.agg == "avg" and x.name != m.name), None)
    if other and small:
        out.append(Suggestion(question=f"{_label(other)} by {small[0].label}", kind="compare",
                              reason="A second measure across the same groups."))
    why = _why_suggestion(layer, profile, path, m)
    if why:
        out.insert(min(2, len(out)), why)
    return out[:MAX]


def _why_suggestion(layer: SemanticLayer, profile: DatasetProfile, path: Path, m: Metric) -> Suggestion | None:
    """Only when the last complete period moved enough to be worth explaining."""
    if not layer.time_column or m.agg not in ("sum", "count", "avg"):
        return None
    try:
        r = analyse(ir=QueryIR(metrics=[m.name]), layer=layer, profile=profile, path=path)
    except (WhyError, Exception) as e:  # a suggestion must never break the page
        log.debug("no why suggestion: %s", e)
        return None
    if r.pct is None or abs(r.pct) < WHY_THRESHOLD:
        return None
    word = "drop" if r.direction == "down" else "rise"
    return Suggestion(question=f"Why did {m.label.lower()} {word}?", kind="why",
                      reason=f"{m.label} moved {abs(r.pct) * 100:.0f}% from {r.previous.label} to {r.current.label}.")


__all__ = ["Suggestion", "suggest"]
