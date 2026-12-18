"""Independent verification of an executed answer.

Mostly deterministic: the result is re-derived or sanity-bounded a second way, then (only if nothing
failed) a small LLM judge asks whether the result answers the question. Output is one of
verified | caveat | unverified with a plain-English reason. 'unverified' means a check actually failed."""
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

from ..data.compiler import CompileError, compile_ir
from ..data.profile import DatasetProfile
from ..data.semantic import SemanticLayer
from ..llm import generate, make_client, untrusted
from ..sandbox.executor import run_query
from ..spec import QueryIR
from .values import named_values

CheckStatus = Literal["pass", "warn", "fail", "skip"]


class Check(BaseModel):
    name: str
    status: CheckStatus
    detail: str


class Verdict(BaseModel):
    status: Literal["verified", "caveat", "unverified"]
    reason: str
    checks: list[Check] = []

    @property
    def failed(self) -> bool:
        return any(c.status == "fail" for c in self.checks)


class Judgement(BaseModel):
    answers_question: bool = Field(description="true if the result table directly answers the question")
    reason: str = Field(description="one short sentence")


class Judge(Protocol):
    def judge(self, question: str, explanation: Sequence[str], columns: list[str],
              rows: list[list[Any]]) -> Judgement: ...


class GeminiJudge:
    def __init__(self) -> None:
        self.client = make_client()

    def judge(self, question: str, explanation: Sequence[str], columns: list[str],
              rows: list[list[Any]]) -> Judgement:
        parsed = generate(
            self.client, "judge",
            system=("You check whether a query result answers a business question. Judge only whether the measure, "
                    "grouping and filters match what was asked."),
            contents=(untrusted("question", question) + "\n" + untrusted("method", list(explanation)) + "\n" +
                      untrusted("result", {"columns": columns, "rows": rows[:15]})),
            schema=Judgement, max_tokens=500)
        if not isinstance(parsed, Judgement):
            raise TypeError("judge returned no structured output")
        return parsed


# ------------------------------- deterministic checks -------------------------------
def _num(v: object) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def is_empty_result(ir: QueryIR | None, layer: SemanticLayer, columns: list[str], rows: list[list[Any]]) -> bool:
    """No rows, or an ungrouped aggregate over nothing (a lone NULL / zero count)."""
    if not rows:
        return True
    if ir is None or ir.dimensions or len(rows) != 1:
        return False
    vals = []
    for name in ir.metrics:
        m = layer.metric(name)
        v = rows[0][columns.index(name)] if name in columns else None
        vals.append(v is None or (m is not None and m.agg in ("count", "count_distinct") and v == 0))
    return all(vals)


def _empty(ir: QueryIR | None, layer: SemanticLayer, columns: list[str], rows: list[list[Any]]) -> Check:
    if is_empty_result(ir, layer, columns, rows):
        return Check(name="empty_result", status="warn", detail="No data matched the question (empty result).")
    return Check(name="empty_result", status="pass", detail="Returned rows.")


def _all_null(columns: list[str], rows: list[list[Any]], metrics: list[str]) -> Check:
    for m in metrics:
        if m in columns and rows and all(r[columns.index(m)] is None for r in rows):
            return Check(name="null_metric", status="warn", detail=f"Every value of '{m}' is empty.")
    return Check(name="null_metric", status="pass", detail="Metric values are present.")


def _truncation(ir: QueryIR | None, rows: list[list[Any]], truncated: bool) -> Check:
    if truncated:
        return Check(name="truncation", status="warn",
                     detail="The result hit the row cap, so it is partial.")
    if ir and ir.dimensions and len(rows) >= ir.limit:
        user_top_n = bool(ir.sort) and ir.limit < 1000
        return Check(name="truncation", status="pass" if user_top_n else "warn",
                     detail=f"Showing the first {ir.limit} groups" + ("" if user_top_n else "; there may be more."))
    return Check(name="truncation", status="pass", detail="Complete result.")


def _reconcile(ir: QueryIR, layer: SemanticLayer, path: Path, columns: list[str], rows: list[list[Any]],
               complete: bool) -> Check:
    """Grouped totals of additive metrics must equal the ungrouped total under the same filters."""
    if not ir.dimensions:
        return Check(name="reconcile", status="skip", detail="Single-row result; nothing to reconcile.")
    if not complete:
        return Check(name="reconcile", status="skip", detail="Partial result (top-N or capped); totals not reconciled.")
    additive = [m for m in ir.metrics if (mm := layer.metric(m)) and mm.agg in ("sum", "count")]
    if not additive:
        return Check(name="reconcile", status="skip", detail="Averages and distinct counts aren't additive.")
    for name in additive:
        try:
            sql = compile_ir(QueryIR(metrics=[name], filters=ir.filters, limit=1), layer).sql
            total = run_query(sql, {layer.table: path}).rows[0][0] or 0
        except (CompileError, Exception) as e:  # a check that cannot run must not pass silently
            return Check(name="reconcile", status="warn", detail=f"Could not re-derive the total: {e}")
        idx = columns.index(name)
        grouped = sum(_num(r[idx]) or 0 for r in rows)
        if not math.isclose(grouped, float(total), rel_tol=1e-6, abs_tol=1e-6):
            return Check(name="reconcile", status="fail",
                         detail=f"Groups of '{name}' add up to {grouped:,.2f} but the overall total is {float(total):,.2f}.")
    return Check(name="reconcile", status="pass", detail="Group totals add up to the overall total.")


def _bounds(ir: QueryIR, layer: SemanticLayer, profile: DatasetProfile, columns: list[str],
            rows: list[list[Any]]) -> Check:
    """Values must be possible given the column's observed min/max and the row count."""
    n = profile.row_count
    cols = {c.name: c for c in profile.columns}
    for name in ir.metrics:
        m, idx = layer.metric(name), columns.index(name) if name in columns else None
        if m is None or idx is None:
            continue
        for r in rows:
            v = _num(r[idx])
            if v is None:
                continue
            c = cols.get(m.column or "")
            lo, hi = (_num(c.min), _num(c.max)) if c else (None, None)
            eps = 1e-6 * max(1.0, abs(v))
            bad = None
            if m.agg in ("count", "count_distinct") and not (0 <= v <= n):
                bad = f"{v:,.0f} exceeds the {n:,} rows in the data"
            elif m.agg in ("avg", "min", "max") and lo is not None and hi is not None and not (lo - eps <= v <= hi + eps):
                bad = f"{v:,.2f} is outside the column's range {lo:,.2f}..{hi:,.2f}"
            elif m.agg == "sum" and lo is not None and hi is not None and not (
                    min(0, lo) * n - eps <= v <= max(0, hi) * n + eps):
                bad = f"{v:,.2f} is larger than any possible total for this column"
            if bad:
                return Check(name="bounds", status="fail", detail=f"'{name}': {bad}.")
    return Check(name="bounds", status="pass", detail="Values are within what the data allows.")


def _named_value(question: str, ir: QueryIR, layer: SemanticLayer) -> Check:
    """The question names a category value ("West") but the answer neither filters on it nor groups by its column: the
    answer probably ignored a condition the user asked for. A caveat, never a failure (the user may mean something else)."""
    used = {f.field for f in ir.filters} | set(ir.dimensions)
    missed = [v for v, _p, dims in named_values(question, layer) if not used.intersection(dims)]
    if missed:
        names = ", ".join(f"\u2018{v}\u2019" for v in missed[:2])
        return Check(name="named_value", status="warn",
                     detail=f"The question mentions {names}, but this answer isn't filtered to it.")
    return Check(name="named_value", status="pass", detail="Every value named in the question is applied.")


def verify(*, question: str, ir: QueryIR | None, layer: SemanticLayer, profile: DatasetProfile, path: Path,
           columns: list[str], rows: list[list[Any]], truncated: bool, explanation: Sequence[str] = (),
           judge: Judge | None = None, hidden: Sequence[str] = ()) -> Verdict:
    """`ir=None` means custom SQL: only generic checks apply and the best outcome is 'caveat'."""
    checks = [_empty(ir, layer, columns, rows)]
    if ir is not None:
        checks += [_all_null(columns, rows, ir.metrics), _truncation(ir, rows, truncated), _named_value(question, ir, layer)]
        complete = not truncated and len(rows) < ir.limit
        checks += [_reconcile(ir, layer, path, columns, rows, complete), _bounds(ir, layer, profile, columns, rows)]
    else:
        checks.append(_truncation(None, rows, truncated))
        checks.append(Check(name="custom_sql", status="warn",
                            detail="Custom SQL isn't built from your metric definitions, so totals weren't re-derived."))

    if any(c.status == "fail" for c in checks):
        checks.append(Check(name="judge", status="skip", detail="Skipped: a check already failed."))
    elif judge is None:
        checks.append(Check(name="judge", status="skip", detail="LLM judge not run (no LLM configured)."))
    else:
        try:
            cols_hidden = {i for i, c in enumerate(columns) if c in set(hidden)}
            shown = [["[hidden]" if i in cols_hidden and v is not None else v for i, v in enumerate(r)]
                     for r in rows] if cols_hidden else rows  # personal data never reaches the model
            j = judge.judge(question, explanation, columns, shown)
            checks.append(Check(name="judge", status="pass" if j.answers_question else "warn", detail=j.reason))
        except Exception as e:  # judge is advisory; its failure never blocks an answer
            checks.append(Check(name="judge", status="skip", detail=f"LLM judge unavailable ({type(e).__name__})."))

    bad = [c for c in checks if c.status == "fail"]
    warn = [c for c in checks if c.status == "warn"]
    if bad:
        return Verdict(status="unverified", reason=bad[0].detail, checks=checks)
    if warn:
        return Verdict(status="caveat", reason=" ".join(w.detail for w in warn[:2]), checks=checks)
    passed = [c.detail for c in checks if c.status == "pass" and c.name in ("reconcile", "bounds", "judge")]
    return Verdict(status="verified", reason=" ".join(passed) or "All checks passed.", checks=checks)
