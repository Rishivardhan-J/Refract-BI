"""Driver analysis: "why did this metric change between two periods?"

Everything here is deterministic. Each number comes from a `QueryIR` compiled by `compile_ir` and executed in the
sandbox, so every claim has a query behind it. The LLM (see `narrate.py`) only phrases the result.

Method (additive metrics: sum, count):
  * total change = metric(current period) - metric(previous period), under the question's own filters;
  * per dimension, each segment's delta = its value now - its value before; the deltas sum to the total change
    (checked: a failed reconciliation makes the result `unverified`);
  * a segment's *excess* = its share of the change minus its share of the base. A segment that is 25% of revenue but
    explains 70% of the drop stands out; a segment that is half of revenue and explains half of the drop does not;
  * the best dimension is the one whose top segment has the biggest excess; we then drill one level inside it.
Averages are decomposed into mix (more or fewer rows in a segment) and rate (a different average in it).
Distinct counts, min and max are not additive: segments are listed with their own before / after, with no shares."""
import math
import re
import statistics
from datetime import date, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from ..agent.verify import Check, Verdict
from ..data.compiler import compile_ir
from ..data.profile import DatasetProfile
from ..data.semantic import Metric, SemanticLayer
from ..sandbox.executor import run_query
from ..spec import IRFilter, QueryIR

Grain = Literal["week", "month", "quarter", "year"]
MAX_DIMS = 8
MAX_CARDINALITY = 50
MIN_CARDINALITY = 2
TABLE_ROWS = 12
MIN_HISTORY_CHANGES = 6  # periods needed to say what a normal swing looks like
ROUTINE_Z = 1.5  # a change smaller than this many typical swings is treated as noise
PATH_TIE = 0.05  # excess gap below which two candidate paths count as equally good
MIN_SHARE = 0.15  # a segment must explain at least this much of the change to be called a driver
MIN_EXCESS = 0.10
BLANK = "(blank)"


class WhyError(ValueError):
    """The question can't be analysed (no time column, no data in a period, ...). The message is shown to the user."""


class Period(BaseModel):
    start: str  # inclusive, ISO date
    end: str  # inclusive, ISO date
    label: str


class Query(BaseModel):
    label: str
    ir: dict[str, Any]
    sql: str


class Segment(BaseModel):
    dimension: str
    value: str
    before: float
    after: float
    delta: float
    share: float | None = None  # of the total change; None when not additive or the total change is ~0
    base_share: float | None = None  # of the previous-period total
    excess: float | None = None
    mix: float | None = None  # averages only: part of the contribution that comes from row-count shifts
    rate: float | None = None  # averages only: part that comes from a different average within the segment


class Driver(BaseModel):
    claim_id: str
    dimension: str
    dimension_label: str
    value: str
    before: float
    after: float
    delta: float
    share: float | None
    excess: float | None = None
    drill: "Driver | None" = None
    path: list[tuple[str, str]] = []  # [(dimension, value), ...] from the top down


class Claim(BaseModel):
    id: str
    summary: str  # plain-English, numbers formatted exactly as the narration may quote them
    queries: list[Query]


class DimensionTable(BaseModel):
    dimension: str
    label: str
    score: float
    segments: list[Segment]  # top TABLE_ROWS by |delta|


class WhyResult(BaseModel):
    metric: str
    metric_label: str
    agg: str
    additive: bool
    grain: Grain
    current: Period
    previous: Period
    before: float
    after: float
    delta: float
    pct: float | None
    direction: Literal["up", "down", "flat"]
    asked_direction: Literal["up", "down"] | None = None
    drivers: list[Driver]
    tables: list[DimensionTable]
    claims: list[Claim]
    filters_note: str | None = None
    routine: bool = False  # the change is within this metric's usual period-to-period swing: no cause is named
    typical_pct: float | None = None  # typical size of a period-to-period change, as a share of the average level
    z: float | None = None
    assumptions: list[str] = []
    notes: list[str]
    verdict: Verdict
    narration: list[dict[str, Any]] = []
    narration_source: str = "template"


# ----------------------------------- formatting -----------------------------------
def fmt_num(x: float) -> str:
    a = abs(x)
    if a >= 1000:
        return f"{x:,.0f}"
    if a >= 100:
        return f"{x:,.1f}".rstrip("0").rstrip(".")
    return f"{x:,.2f}".rstrip("0").rstrip(".")


def fmt_signed(x: float) -> str:
    return ("+" if x > 0 else "−" if x < 0 else "") + fmt_num(abs(x))


def fmt_pct(x: float, signed: bool = False) -> str:
    s = f"{abs(x) * 100:.1f}".rstrip("0").rstrip(".")
    return ((("+" if x > 0 else "−" if x < 0 else "") if signed else "") + s + "%")


# ----------------------------------- periods -----------------------------------
def _month_start(d: date, months: int = 0) -> date:
    i = d.year * 12 + d.month - 1 + months
    return date(i // 12, i % 12 + 1, 1)


def bucket(d: date, grain: Grain) -> tuple[date, date]:
    """(first day, last day) of the calendar bucket containing `d`."""
    if grain == "week":
        s = d - timedelta(days=d.weekday())  # Monday, like DuckDB's date_trunc('week')
        return s, s + timedelta(days=6)
    if grain == "month":
        s = _month_start(d)
        return s, _month_start(d, 1) - timedelta(days=1)
    if grain == "quarter":
        s = date(d.year, (d.month - 1) // 3 * 3 + 1, 1)
        return s, _month_start(s, 3) - timedelta(days=1)
    return date(d.year, 1, 1), date(d.year, 12, 31)


def _prev_bucket(start: date, grain: Grain) -> tuple[date, date]:
    return bucket(start - timedelta(days=1), grain)


def label_for(start: date, grain: Grain) -> str:
    if grain == "month":
        return start.strftime("%b %Y")
    if grain == "quarter":
        return f"Q{(start.month - 1) // 3 + 1} {start.year}"
    if grain == "year":
        return str(start.year)
    return f"week of {start.isoformat()}"


def pick_grain(first: date, last: date) -> Grain:
    days = (last - first).days + 1
    if days <= 120:
        return "week"
    return "month" if days <= 1500 else "quarter" if days <= 3000 else "year"


def parse_date(v: Any) -> date:
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError as e:
        raise WhyError(f"'{v}' is not a date (use YYYY-MM-DD).") from e


def _time_dim(layer: SemanticLayer, profile: DatasetProfile) -> tuple[str, str]:
    col = layer.time_column
    if not col or layer.dimension(col) is None:
        raise WhyError("This dataset has no date column, so there is no 'before' to compare with. "
                       "Try asking for the metric by a category instead.")
    prof = next((c for c in profile.columns if c.name == col), None)
    return col, (prof.dtype.upper() if prof else "DATE")


def _bounds(path: Path, layer: SemanticLayer, col: str, base_filters: list[IRFilter]) -> tuple[date, date]:
    """First and last day with data under the question's own filters."""
    q = '"' + col.replace('"', '""') + '"'
    t = '"' + layer.table.replace('"', '""') + '"'
    r = run_query(f"SELECT CAST(MIN({q}) AS VARCHAR), CAST(MAX({q}) AS VARCHAR) FROM {t}", {layer.table: path})
    lo, hi = r.rows[0] if r.rows else (None, None)
    if not lo or not hi:
        raise WhyError(f"The date column '{col}' is empty.")
    return parse_date(lo), parse_date(hi)


def resolve_periods(first: date, last: date, grain: Grain | None = None, point: str | None = None,
                    explicit: tuple[date, date, date, date] | None = None) -> tuple[Grain, Period, Period, list[str]]:
    """Choose the two periods to compare. Default: the last *complete* bucket against the one before it.
    A trailing partial bucket is excluded (a half-finished month always "falls"); say so in the notes."""
    notes: list[str] = []
    if explicit:
        cs, ce, ps, pe = explicit
        if cs > ce or ps > pe:
            raise WhyError("A period ends before it starts.")
        g = grain or pick_grain(first, last)
        return (g, Period(start=cs.isoformat(), end=ce.isoformat(), label=f"{cs} to {ce}"),
                Period(start=ps.isoformat(), end=pe.isoformat(), label=f"{ps} to {pe}"), notes)
    g = grain or pick_grain(first, last)
    if point:
        cs, ce = bucket(parse_date(point), g)
        if cs > last or ce < first:
            raise WhyError(f"There is no data for {label_for(cs, g)}.")
        if ce > last:
            notes.append(f"{label_for(cs, g)} is not finished: the data ends on {last}.")
    else:
        cs, ce = bucket(last, g)
        if ce > last:  # the newest bucket is partial: compare the one before it
            notes.append(f"{label_for(cs, g)} is incomplete (data ends {last}), so it was left out.")
            cs, ce = _prev_bucket(cs, g)
    ps, pe = _prev_bucket(cs, g)
    if pe < first:
        raise WhyError(f"There is only one {g} of data, so there is nothing to compare it with.")
    if ps < first:
        notes.append(f"The data starts {first}, so the earlier period ({label_for(ps, g)}) is only partly covered.")
    return (g, Period(start=cs.isoformat(), end=ce.isoformat(), label=label_for(cs, g)),
            Period(start=ps.isoformat(), end=pe.isoformat(), label=label_for(ps, g)), notes)


# ----------------------------------- queries -----------------------------------
def _period_filter(col: str, dtype: str, p: Period) -> IRFilter:
    hi = p.end + (" 23:59:59.999999" if dtype.startswith("TIMESTAMP") else "")
    return IRFilter(field=col, op="between", value=[p.start, hi])


def _augment(layer: SemanticLayer, m: Metric) -> SemanticLayer:
    """For averages, add the sum and the non-null count of the same column so segments can be weighted exactly."""
    if m.agg != "avg" or not m.column:
        return layer
    extra = [Metric(name="__why_sum", label="sum", agg="sum", column=m.column),
             Metric(name="__why_n", label="n", agg="count", column=m.column)]
    return layer.model_copy(update={"metrics": [*layer.metrics, *extra]})


class _Runner:
    def __init__(self, layer: SemanticLayer, path: Path, col: str, dtype: str, base: list[IRFilter], m: Metric,
                 cur: Period, prev: Period) -> None:
        self.layer, self.path, self.col, self.dtype, self.base, self.m = _augment(layer, m), path, col, dtype, base, m
        self.cur, self.prev = cur, prev
        self.queries: dict[str, Query] = {}

    @property
    def additive(self) -> bool:
        return self.m.agg in ("sum", "count")

    def _metrics(self) -> list[str]:
        return [self.m.name, "__why_sum", "__why_n"] if self.m.agg == "avg" and self.m.column else [self.m.name]

    def run(self, p: Period, dims: list[str], extra: list[IRFilter], tag: str) -> list[list[Any]]:
        ir = QueryIR(metrics=self._metrics(), dimensions=dims,
                     filters=[*self.base, *extra, _period_filter(self.col, self.dtype, p)], limit=10_000)
        c = compile_ir(ir, self.layer)
        r = run_query(c.sql, {self.layer.table: self.path})
        if r.truncated or len(r.rows) >= 10_000:
            raise WhyError("Too many segments to analyse reliably.")
        self.queries[f"{tag}|{p.label}"] = Query(label=f"{self.m.label}, {p.label}", ir=ir.model_dump(), sql=c.sql)
        return [list(x) for x in r.rows]

    def history(self, grain: str, first: date, last: date) -> tuple[list[float], Query | None]:
        """Metric value for every *complete* period in the data (partial first/last buckets are dropped)."""
        ir = QueryIR(metrics=self._metrics(), dimensions=[self.col], time_grain=grain, filters=list(self.base),  # type: ignore[arg-type]
                     sort=[], limit=2000)
        c = compile_ir(ir, self.layer)
        res = run_query(c.sql, {self.layer.table: self.path})
        if res.truncated:
            return [], None
        vals: list[float] = []
        for row in res.rows:
            start = parse_date(row[0])
            b0, b1 = bucket(start, grain)  # type: ignore[arg-type]
            if b0 < first or b1 > last:
                continue
            v = _num(row[1])
            if self.m.agg == "avg":
                v = _num(row[2]) / _num(row[3]) if _num(row[3]) else 0.0
            vals.append(v)
        return vals, Query(label=f"{self.m.label} per {grain}", ir=ir.model_dump(), sql=c.sql)

    def pair(self, dims: list[str], extra: list[IRFilter], tag: str) -> tuple[dict, dict]:
        """{segment key: (value, sum, n)} for the current and previous period."""
        def load(p: Period) -> dict:
            out: dict = {}
            nd = len(dims)
            for row in self.run(p, dims, extra, tag):
                key = tuple(BLANK if v is None else str(v) for v in row[:nd])
                vals = row[nd:]
                out[key] = (_num(vals[0]), _num(vals[1]) if len(vals) > 1 else 0.0, _num(vals[2]) if len(vals) > 2 else 0.0)
            return out
        return load(self.cur), load(self.prev)


def _num(v: Any) -> float:
    return 0.0 if v is None else float(v)


def _contrib(r: _Runner, now: dict, was: dict, key: tuple, tot_n: tuple[float, float]) -> tuple[float, float, float | None, float | None, float | None]:
    """(before, after, contribution, mix, rate) of one segment. For additive metrics the contribution is the delta of
    the segment's own value. For averages it is its weighted share: w1*a1 - w0*a0 (weights = share of non-null rows),
    split by the midpoint rule into mix ((w1-w0) * mean avg) and rate (mean weight * (a1-a0))."""
    n1, n0 = tot_n
    v1, s1, c1 = now.get(key, (0.0, 0.0, 0.0))
    v0, s0, c0 = was.get(key, (0.0, 0.0, 0.0))
    if r.m.agg != "avg":
        return v0, v1, v1 - v0, None, None
    w1 = c1 / n1 if n1 else 0.0
    w0 = c0 / n0 if n0 else 0.0
    a1 = s1 / c1 if c1 else 0.0
    a0 = s0 / c0 if c0 else 0.0
    contrib = w1 * a1 - w0 * a0
    if c1 and c0:
        rate = (w0 + w1) / 2 * (a1 - a0)
        mix = (w1 - w0) * (a0 + a1) / 2
    else:  # the segment appeared or vanished: all of it is mix
        rate, mix = 0.0, contrib
    return (a0 if c0 else 0.0), (a1 if c1 else 0.0), contrib, mix, rate


def _segments(r: _Runner, dims: list[str], extra: list[IRFilter], tag: str, total_delta: float,
              total_before: float) -> list[Segment]:
    now, was = r.pair(dims, extra, tag)
    n1 = sum(v[2] for v in now.values())
    n0 = sum(v[2] for v in was.values())
    out: list[Segment] = []
    for key in sorted(set(now) | set(was)):
        before, after, contrib, mix, rate = _contrib(r, now, was, key, (n1, n0))
        seg = Segment(dimension=dims[-1], value=" / ".join(key), before=before, after=after,
                      delta=contrib if r.additive or r.m.agg == "avg" else after - before, mix=mix, rate=rate)
        if r.additive or r.m.agg == "avg":
            if not math.isclose(total_delta, 0.0, abs_tol=1e-9 * max(1.0, abs(total_before))):
                seg.share = contrib / total_delta
            base = (was.get(key, (0.0, 0.0, 0.0))[0] if r.additive else
                    (was.get(key, (0, 0, 0))[2] / n0 * was.get(key, (0, 0, 0))[0] if n0 else 0.0))
            seg.base_share = base / total_before if total_before else None
            if seg.share is not None and seg.base_share is not None:
                seg.excess = seg.share - seg.base_share
        out.append(seg)
    return out


def _score(segs: list[Segment], direction: str) -> tuple[float, Segment | None]:
    """The dimension's score is the excess of its best segment moving in the direction of the total change."""
    cands = [s for s in segs if s.excess is not None and s.share is not None and s.share > 0]
    if not cands:
        by = sorted((s for s in segs if (s.delta < 0) == (direction == "down") and s.delta != 0),
                    key=lambda s: -abs(s.delta))
        return 0.0, (by[0] if by else None)
    best = max(cands, key=lambda s: (s.excess or 0.0, abs(s.delta)))
    return best.excess or 0.0, best


def _check_dims(layer: SemanticLayer, profile: DatasetProfile, base: list[IRFilter]) -> tuple[list[str], list[str]]:
    pinned = {f.field for f in base if f.op == "eq"}
    notes: list[str] = []
    out: list[str] = []
    for d in layer.dimensions:
        if d.kind == "temporal" or d.name in pinned:
            continue
        prof = next((c for c in profile.columns if c.name == d.name), None)
        n = prof.distinct_count if prof else 0
        if n < MIN_CARDINALITY:
            continue
        if n > MAX_CARDINALITY:
            notes.append(f"Skipped {d.label}: {n} distinct values is too many to explain a change.")
            continue
        out.append(d.name)
    if len(out) > MAX_DIMS:
        notes.append(f"Looked at the first {MAX_DIMS} of {len(out)} categories.")
    return out[:MAX_DIMS], notes


# ----------------------------------- main entry -----------------------------------
def analyse(*, ir: QueryIR, layer: SemanticLayer, profile: DatasetProfile, path: Path,
            grain: Grain | None = None, point: str | None = None,
            explicit: tuple[date, date, date, date] | None = None,
            asked_direction: Literal["up", "down"] | None = None) -> WhyResult:
    m = layer.metric(ir.metrics[0])
    if m is None:
        raise WhyError(f"Unknown metric: {ir.metrics[0]}")
    col, dtype = _time_dim(layer, profile)
    base = [f for f in ir.filters if f.field != col or f.op == "eq"]
    dropped_time = len(base) != len(ir.filters)
    first, last = _bounds(path, layer, col, base)
    g, cur, prev, notes = resolve_periods(first, last, grain, point, explicit)
    if dropped_time:
        notes.append("A date filter in the question was replaced by the two periods being compared.")
    r = _Runner(layer, path, col, dtype, base, m, cur, prev)

    # total
    tot_now, tot_was = r.pair([], [], "total")
    t1, t0 = tot_now.get((), (0.0, 0.0, 0.0)), tot_was.get((), (0.0, 0.0, 0.0))
    if m.agg == "avg":
        after = t1[1] / t1[2] if t1[2] else 0.0
        before = t0[1] / t0[2] if t0[2] else 0.0
        if not t1[2] or not t0[2]:
            raise WhyError(f"There are no rows with a value in {cur.label if not t1[2] else prev.label}.")
    else:
        after, before = t1[0], t0[0]
        if m.agg in ("count", "sum") and t0[0] == 0 and t1[0] == 0:
            raise WhyError(f"There is no data in either {prev.label} or {cur.label} for this question.")
    delta = after - before
    pct = delta / abs(before) if before else None
    direction: Literal["up", "down", "flat"] = (
        "flat" if math.isclose(delta, 0.0, abs_tol=1e-9 * max(1.0, abs(before))) else "up" if delta > 0 else "down")

    routine, typical, z, hist_q = False, None, None, None
    try:
        hist, hist_q = r.history(g, first, last)
    except Exception:  # significance is a bonus check: never let it block the analysis
        hist = []
    others = hist  # complete periods only
    if len(others) >= MIN_HISTORY_CHANGES + 1:
        diffs = [b - a for a, b in pairwise(others)]
        # leave out the very change being explained so a big shock does not widen its own yardstick
        mean_level = sum(others) / len(others)
        pool = [d for d in diffs if not math.isclose(d, delta, rel_tol=1e-9, abs_tol=1e-9)] or diffs
        # robust spread (MAD): a few calendar-driven jumps (28 vs 31 days) must not hide a real shock
        med = statistics.median(pool)
        sd = 1.4826 * statistics.median([abs(d - med) for d in pool]) if len(pool) > 1 else 0.0
        if sd > 0 and mean_level:
            z = abs(delta) / sd
            typical = sd / abs(mean_level)
            routine = z < ROUTINE_Z
    if routine:
        notes.append(f"This change is within the usual swing for {m.label.lower()} (typically about "
                     f"{fmt_pct(typical or 0)} from one {g} to the next), so no single cause stands out.")

    dims, dim_notes = _check_dims(layer, profile, base)
    notes += dim_notes
    tables: list[DimensionTable] = []
    checks: list[Check] = []
    all_segs: dict[str, list[Segment]] = {}
    scored: list[tuple[float, str, Segment | None]] = []
    for d in dims:
        segs = _segments(r, [d], [], f"d:{d}", delta, before)
        all_segs[d] = segs
        if r.additive or m.agg == "avg":
            total = sum(s.delta for s in segs)
            ok = math.isclose(total, delta, rel_tol=1e-6, abs_tol=1e-6 * max(1.0, abs(before)))
            checks.append(Check(name=f"reconcile:{d}", status="pass" if ok else "fail",
                                detail=(f"{layer.dimension(d).label if layer.dimension(d) else d}: segment changes add up to "  # type: ignore[union-attr]
                                        f"the total change ({fmt_signed(delta)})." if ok else
                                        f"{d}: segment changes sum to {fmt_signed(total)} but the total change is {fmt_signed(delta)}.")))
        sc, best = _score(segs, direction)
        scored.append((sc, d, best))
        tables.append(DimensionTable(
            dimension=d, label=layer.dimension(d).label if layer.dimension(d) else d, score=sc,  # type: ignore[union-attr]
            segments=sorted(segs, key=lambda s: -abs(s.delta))[:TABLE_ROWS]))
    tables.sort(key=lambda t: -t.score)
    scored.sort(key=lambda t: -t[0])

    drivers: list[Driver] = []
    claims: list[Claim] = [Claim(id="total", summary=(
        f"{m.label} was {fmt_num(before)} in {prev.label} and {fmt_num(after)} in {cur.label} "
        f"({fmt_signed(delta)}{', ' + fmt_pct(pct, True) if pct is not None else ''})."),
        queries=[r.queries[f"total|{prev.label}"], r.queries[f"total|{cur.label}"]])]
    if hist_q is not None and z is not None:
        claims.append(Claim(id="history", summary=(
            f"Typical {g}-to-{g} swing in {m.label.lower()}: about {fmt_pct(typical or 0)}; this change is "
            f"{z:.1f} times that."), queries=[hist_q]))
    material = direction != "flat" and not routine
    additive_like = r.additive or m.agg == "avg"
    dl_of = lambda d: layer.dimension(d).label if layer.dimension(d) else d
    if material and additive_like:
        # Try the strongest few single segments; keep the path (segment, then segment inside it) whose *smallest* slice
        # carries the change with the biggest excess. That is how a West / Enterprise story beats "Enterprise" alone.
        cands = [(d, b) for _, d, b in scored if b is not None and b.share is not None
                 and b.share >= MIN_SHARE and (b.excess or 0) >= MIN_EXCESS][:3]
        picked: tuple[float, Driver, Segment | None, str | None] | None = None
        for d, b in cands:
            top = Driver(claim_id=f"d:{d}:{b.value}", dimension=d, dimension_label=dl_of(d), value=b.value,
                         before=b.before, after=b.after, delta=b.delta, share=b.share, excess=b.excess,
                         path=[(d, b.value)])
            sub, sub_dim = _drill(r, dims, top, delta, before, direction)
            score = (sub.excess if sub is not None and sub.excess is not None else b.excess) or 0.0
            # near-ties go to the broader segment: a deeper slice that explains no more is usually noise-fitting
            if (picked is None or score > picked[0] + PATH_TIE
                    or (score >= picked[0] - PATH_TIE and (b.excess or 0) > (picked[1].excess or 0))):
                picked = (max(score, picked[0]) if picked else score, top, sub, sub_dim)
        if picked is not None:
            _, top, sub, sub_dim = picked
            drivers.append(top)
            claims.append(Claim(id=top.claim_id, summary=_segment_summary(top.dimension_label, _seg_of(top), m, True),
                                queries=[r.queries[f"d:{top.dimension}|{prev.label}"],
                                         r.queries[f"d:{top.dimension}|{cur.label}"]]))
            if sub is not None and sub_dim is not None:
                tag = f"drill:{top.dimension}:{top.value}:{sub_dim}"
                cid = f"{top.claim_id}/{sub_dim}:{sub.value}"
                top.drill = Driver(claim_id=cid, dimension=sub_dim, dimension_label=dl_of(sub_dim), value=sub.value,
                                   before=sub.before, after=sub.after, delta=sub.delta, share=sub.share,
                                   excess=sub.excess, path=[*top.path, (sub_dim, sub.value)])
                claims.append(Claim(id=cid, summary=f"Within {top.value}: " + _segment_summary(
                    dl_of(sub_dim), sub, m, True), queries=[r.queries[f"{tag}|{prev.label}"],
                                                             r.queries[f"{tag}|{cur.label}"]]))
    elif material:  # not additive: list the biggest movers with their own before and after, no shares
        for _, d, best in scored[:3]:
            if best is None:
                continue
            cid = f"d:{d}:{best.value}"
            drivers.append(Driver(claim_id=cid, dimension=d, dimension_label=dl_of(d), value=best.value,
                                  before=best.before, after=best.after, delta=best.delta, share=None,
                                  path=[(d, best.value)]))
            claims.append(Claim(id=cid, summary=_segment_summary(dl_of(d), best, m, False),
                                queries=[r.queries[f"d:{d}|{prev.label}"], r.queries[f"d:{d}|{cur.label}"]]))

    if drivers and (r.additive or m.agg == "avg") and drivers[0].value != BLANK:
        _secondary(r, layer, dims, drivers, claims, delta, before, direction)

    verdict = _verdict(checks, r, notes, bool(dims), first, prev)
    return WhyResult(
        metric=m.name, metric_label=m.label, agg=m.agg, additive=r.additive, grain=g, current=cur, previous=prev,
        before=before, after=after, delta=delta, pct=pct, direction=direction, asked_direction=asked_direction,
        routine=routine, typical_pct=typical, z=z,
        drivers=drivers, tables=tables, claims=claims, notes=notes, verdict=verdict,
        filters_note=("Filtered to " + ", ".join(f"{f.field} {f.op} {f.value}" for f in base)) if base else None)


def _seg_of(d: "Driver") -> Segment:
    return Segment(dimension=d.dimension, value=d.value, before=d.before, after=d.after, delta=d.delta, share=d.share,
                   excess=d.excess)


def _drill(r: _Runner, dims: list[str], top: "Driver", delta: float, before: float,
           direction: str) -> tuple[Segment | None, str | None]:
    """Best segment inside `top`, if the change is concentrated there (it keeps at least half of top's share)."""
    if top.value == BLANK:
        return None, None
    pin = IRFilter(field=top.dimension, op="eq", value=top.value)
    best: tuple[float, str, Segment] | None = None
    for d in dims:
        if d == top.dimension:
            continue
        try:
            segs = _segments(r, [d], [pin], f"drill:{top.dimension}:{top.value}:{d}", delta, before)
        except WhyError:
            continue
        sc, b = _score(segs, direction)
        if (b is not None and b.share is not None and top.share is not None and b.share >= MIN_SHARE
                and b.share >= 0.5 * top.share and (best is None or sc > best[0])):
            best = (sc, d, b)
    return (best[2], best[1]) if best else (None, None)


def _secondary(r: _Runner, layer: SemanticLayer, dims: list[str], drivers: list[Driver], claims: list[Claim],
               delta: float, before: float, direction: str) -> None:
    """Does anything else matter once the primary driver's segment is set aside? Shares stay relative to the original
    total change, so a second driver is only added if it explains a real part of what is left."""
    top = drivers[0]
    out = IRFilter(field=top.dimension, op="neq", value=top.value)
    best: tuple[float, str, Segment] | None = None
    for d in dims:
        if d == top.dimension:
            continue
        try:
            segs = _segments(r, [d], [out], f"rest:{d}", delta, before)
        except WhyError:
            continue
        sc, b = _score(segs, direction)
        if b is not None and b.share is not None and b.share >= MIN_SHARE and (b.excess or 0) >= MIN_EXCESS \
                and (best is None or sc > best[0]):
            best = (sc, d, b)
    if best is None:
        return
    _, d, b = best
    dl = layer.dimension(d).label if layer.dimension(d) else d  # type: ignore[union-attr]
    cid = f"rest:{d}:{b.value}"
    drivers.append(Driver(claim_id=cid, dimension=d, dimension_label=dl, value=b.value, before=b.before,
                          after=b.after, delta=b.delta, share=b.share, path=[(d, b.value)]))
    claims.append(Claim(id=cid, summary=f"Outside {top.value}: " + _segment_summary(dl, b, r.m, True),
                        queries=[r.queries[f"rest:{d}|{r.prev.label}"], r.queries[f"rest:{d}|{r.cur.label}"]]))


def _segment_summary(label: str, s: Segment, m: Metric, additive: bool) -> str:
    base = f"{label}: {s.value}: {fmt_num(s.before)} → {fmt_num(s.after)} ({fmt_signed(s.after - s.before)})"
    if additive and s.share is not None:
        base += f", {fmt_pct(s.share)} of the total change"
    return base + "."


def _verdict(checks: list[Check], r: _Runner, notes: list[str], any_dims: bool, first: date, prev: Period) -> Verdict:
    if not r.additive and r.m.agg != "avg":
        checks.append(Check(name="additive", status="warn",
                            detail=f"{r.m.label} is not additive, so segment shares are not shown; "
                                   "segments are listed with their own before and after."))
    if date.fromisoformat(prev.start) < first:
        checks.append(Check(name="partial_previous", status="warn", detail="The earlier period is only partly covered."))
    if not any_dims:
        checks.append(Check(name="dimensions", status="warn", detail="No category had a usable number of values to break the change down."))
    unfinished = any("not finished" in n for n in notes)
    checks.append(Check(name="complete_periods", status="warn" if unfinished else "pass",
                        detail=("The period you picked is not finished yet." if unfinished else
                                "Both periods are complete" + (" (an incomplete trailing period was left out)."
                                                               if any("incomplete" in n for n in notes) else "."))))
    if any(c.status == "fail" for c in checks):
        return Verdict(status="unverified", reason="The segment changes do not add up to the total change.", checks=checks)
    if any(c.status == "warn" for c in checks):
        return Verdict(status="caveat", reason=next(c.detail for c in checks if c.status == "warn"), checks=checks)
    return Verdict(status="verified", reason="Segment changes add up to the total change; both periods are complete.",
                   checks=checks)


# ----------------------------------- question helpers -----------------------------------
WHY_RE = re.compile(r"\bwhy\b|\bwhat (?:drove|caused|is driving|explains|happened)\b|\bexplain (?:the|why)\b"
                    r"|\broot cause\b|\breason (?:for|behind)\b", re.IGNORECASE)
DOWN_RE = re.compile(r"\b(drop|dropped|fall|fell|falling|decline|declined|decrease|decreased|down|lower|dip|dipped|"
                     r"slump|worse|shrink|shrank|lost|loss)\b", re.IGNORECASE)
UP_RE = re.compile(r"\b(rise|rose|risen|increase|increased|grew|grow|growth|up|jump|jumped|higher|spike|spiked|surge|"
                   r"improve|improved|gain|gained)\b", re.IGNORECASE)
_STRIP = [
    r"\bwhy\b(?:\s+(?:did|has|have|is|are|does|do|was|were|would|will))?",
    r"\bwhat\s+(?:drove|caused|is driving|explains|happened to|is behind|was behind)\b",
    r"\bexplain\b(?:\s+(?:the|why))?", r"\broot cause of\b", r"\breason (?:for|behind)\b",
    r"\bthe\s+(?:drop|fall|decline|decrease|dip|rise|increase|jump|spike|change)\s+in\b",
    (r"\b(?:drop|dropped|fall|fell|falling|decline|declined|decrease|decreased|down|lower|dip|dipped|rise|rose|risen|"
     r"increase|increased|grew|grow|up|jump|jumped|higher|spike|spiked|surge|change|changed|move|moved|went|go|goes|going|gone|"
     r"(?:last|this|previous|that|the) (?:month|week|quarter|year))\b"),
]


def is_why_question(q: str) -> bool:
    return bool(WHY_RE.search(q))


def asked_direction(q: str) -> Literal["up", "down"] | None:
    d, u = bool(DOWN_RE.search(q)), bool(UP_RE.search(q))
    return "down" if d and not u else "up" if u and not d else None


def strip_why(q: str) -> str:
    """'Why did revenue drop last month?' -> 'revenue': what is left names the metric (and any filters)."""
    out = q
    for pat in _STRIP:
        out = re.sub(pat, " ", out, flags=re.IGNORECASE)
    out = re.sub(r"[?!.,]+", " ", out)
    return re.sub(r"\s+", " ", out).strip()
