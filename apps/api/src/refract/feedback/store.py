"""Feedback store. Every function takes the caller's workspace id first; a foreign id behaves like a missing one.

The snapshot of what the user saw is taken here, from the run's own terminal event, never from the client, so a
👎 can't be forged to point at a different answer and the eval case can't be spoofed."""
import uuid
from typing import Any, Literal

import sqlalchemy as sa
from pydantic import BaseModel, Field

from ..agent import runs
from ..data import store as datasets
from ..db import session
from ..db.engine import now_iso
from ..db.models import FeedbackRow
from ..sandbox.executor import SQLValidationError, run_query

Reason = Literal["wrong_number", "misunderstood", "wrong_chart", "missing_data", "slow", "other"]
SNAPSHOT_ROWS = 50
SQL_KINDS = ("sql", "ambiguous", "unanswerable")


class FeedbackError(ValueError):
    pass


class NotFound(FeedbackError):
    pass


class Conflict(FeedbackError):
    pass


class FeedbackIn(BaseModel):
    verdict: Literal["up", "down"]
    reasons: list[Reason] = Field(default_factory=list, max_length=6)
    comment: str = Field(default="", max_length=1000)


class Expected(BaseModel):
    """What the right behaviour was, as decided at triage."""

    kind: Literal["sql", "ambiguous", "unanswerable"]
    sql: str | None = Field(default=None, max_length=4000)  # kind=sql: the reference query
    readings: list[str] = Field(default_factory=list, max_length=3)  # kind=ambiguous: the reasonable readings
    category: str | None = Field(default=None, max_length=24)


class TriageIn(BaseModel):
    triage: Literal["new", "accepted", "rejected"] | None = None
    expected: Expected | None = None


class Feedback(BaseModel):
    id: str
    dataset_id: str
    dataset_name: str
    run_id: str
    dataset_version: int
    kind: Literal["answer", "why"]
    verdict: Literal["up", "down"]
    question: str
    reasons: list[str]
    comment: str
    snapshot: dict[str, Any]
    triage: Literal["new", "accepted", "rejected"]
    expected: Expected | None
    created_at: str
    updated_at: str


def _out(r: FeedbackRow) -> Feedback:
    return Feedback(id=r.id, dataset_id=r.dataset_id, dataset_name=r.dataset_name, run_id=r.run_id,
                    dataset_version=r.dataset_version, kind=r.kind, verdict=r.verdict, question=r.question,  # type: ignore[arg-type]
                    reasons=list(r.reasons), comment=r.comment, snapshot=r.snapshot, triage=r.triage,  # type: ignore[arg-type]
                    expected=Expected.model_validate(r.expected) if r.expected else None,
                    created_at=r.created_at, updated_at=r.updated_at)


def snapshot_of(run: runs.Run) -> tuple[str, dict[str, Any], int]:
    """(kind, snapshot, dataset_version) from the run's terminal event."""
    last = run.events[-1] if run.events else None
    if last is None or last.type not in runs.TERMINAL:
        raise Conflict("this run has not finished yet")
    d = last.data
    if last.type == "answer":
        return "answer", {
            "outcome": "answer", "title": d.get("title"), "ir": d.get("ir"), "sql": d.get("sql"),
            "custom_sql": d.get("custom_sql", False), "columns": d.get("columns", []),
            "rows": (d.get("rows") or [])[:SNAPSHOT_ROWS], "truncated": d.get("truncated", False),
            "verification": {k: (d.get("verification") or {}).get(k) for k in ("status", "reason")},
            "source": d.get("source"), "assumptions": d.get("assumptions", []),
        }, int(d.get("dataset_version") or 0)
    if last.type == "why":
        r = d.get("result", {})
        return "why", {
            "outcome": "why", "ir": d.get("ir"), "metric": r.get("metric_label"),
            "periods": [r.get("previous", {}).get("label"), r.get("current", {}).get("label")],
            "before": r.get("before"), "after": r.get("after"), "pct": r.get("pct"),
            "drivers": [{"path": x.get("path"), "share": x.get("share")} for x in r.get("drivers", [])],
            "verification": {k: (r.get("verdict") or {}).get(k) for k in ("status", "reason")},
            "narration": [n.get("text") for n in r.get("narration", [])],
            "claims": [{"id": c.get("id"), "queries": [q.get("sql") for q in c.get("queries", [])]}
                       for c in r.get("claims", [])],
        }, int(d.get("dataset_version") or 0)
    return "answer", {"outcome": last.type, "message": d.get("message"),
                      "options": [o.get("label") for o in d.get("options", [])]}, 0


def submit(ws: str, run_id: str, body: FeedbackIn) -> Feedback:
    run = runs.get(ws, run_id)
    if run is None:
        raise NotFound("run not found")
    kind, snap, version = snapshot_of(run)
    ds = datasets.get(ws, run.dataset_id)
    if ds is not None and kind == "answer":
        snap["table"] = ds.table  # reference SQL for an eval case is written against this table name
    now = now_iso()
    with session() as s:
        row = s.scalar(sa.select(FeedbackRow).where(FeedbackRow.workspace_id == ws, FeedbackRow.run_id == run_id))
        if row is None:
            row = FeedbackRow(id=uuid.uuid4().hex[:12], workspace_id=ws, run_id=run_id, dataset_id=run.dataset_id,
                              dataset_name=ds.name if ds else "", created_at=now, triage="new")
            s.add(row)
        elif row.verdict != body.verdict:  # changing your mind re-opens triage
            row.triage, row.expected = "new", None
        row.kind, row.verdict = kind, body.verdict
        row.dataset_version = version
        row.question = run.question[:600]
        row.reasons = list(dict.fromkeys(body.reasons)) if body.verdict == "down" else []
        row.comment = body.comment.strip() if body.verdict == "down" else ""
        row.snapshot = snap
        row.updated_at = now
        s.flush()
        return _out(row)


def get_for_run(ws: str, run_id: str) -> Feedback | None:
    with session() as s:
        row = s.scalar(sa.select(FeedbackRow).where(FeedbackRow.workspace_id == ws, FeedbackRow.run_id == run_id))
        return _out(row) if row else None


def withdraw(ws: str, run_id: str) -> None:
    with session() as s:
        row = s.scalar(sa.select(FeedbackRow).where(FeedbackRow.workspace_id == ws, FeedbackRow.run_id == run_id))
        if row is None:
            raise NotFound("no feedback for this run")
        s.delete(row)


def list_for(ws: str, dataset_id: str | None = None, triage: str | None = None, verdict: str | None = None,
             limit: int = 200) -> list[Feedback]:
    with session() as s:
        q = sa.select(FeedbackRow).where(FeedbackRow.workspace_id == ws)
        if dataset_id:
            q = q.where(FeedbackRow.dataset_id == dataset_id)
        if triage:
            q = q.where(FeedbackRow.triage == triage)
        if verdict:
            q = q.where(FeedbackRow.verdict == verdict)
        return [_out(r) for r in s.scalars(q.order_by(FeedbackRow.updated_at.desc()).limit(limit))]


def _check_sql(ws: str, fb: FeedbackRow, sql: str) -> None:
    ds = datasets.get(ws, fb.dataset_id)
    if ds is None:
        raise FeedbackError("the dataset for this feedback no longer exists")
    try:
        run_query(sql, {ds.table: datasets.parquet_path(ds.id, ds.version)})
    except SQLValidationError as e:
        raise FeedbackError(f"that SQL is not allowed: {e}") from e
    except Exception as e:
        raise FeedbackError(f"that SQL does not run on this dataset: {str(e).splitlines()[0][:160]}") from e


def triage(ws: str, fb_id: str, body: TriageIn) -> Feedback:
    with session() as s:
        row = s.scalar(sa.select(FeedbackRow).where(FeedbackRow.workspace_id == ws, FeedbackRow.id == fb_id))
        if row is None:
            raise NotFound("feedback not found")
        if body.expected is not None:
            e = body.expected
            if row.kind != "answer":
                raise FeedbackError("only answer feedback can become an eval case")
            if e.kind == "sql":
                if not e.sql:
                    raise FeedbackError("give the correct SQL for this question")
                _check_sql(ws, row, e.sql)
            elif e.kind == "ambiguous":
                if len(e.readings) < 2:
                    raise FeedbackError("an ambiguous question needs at least two readings (SQL)")
                for r in e.readings:
                    _check_sql(ws, row, r)
            row.expected = e.model_dump()
        if body.triage is not None:
            if body.triage == "accepted":
                exp = row.expected or _default_expected(row)
                if exp is None:
                    raise FeedbackError("say what the right behaviour was before accepting")
                row.expected = exp
            row.triage = body.triage
        row.updated_at = now_iso()
        s.flush()
        return _out(row)


def _default_expected(row: FeedbackRow) -> dict | None:
    """👍 on a normal answer: the answer's own SQL is the reference."""
    snap = row.snapshot or {}
    if row.verdict == "up" and row.kind == "answer" and snap.get("outcome") == "answer" and snap.get("sql"):
        return {"kind": "sql", "sql": snap["sql"], "readings": [], "category": None}
    return None


def category_of(snap: dict) -> str:
    ir = snap.get("ir") or {}
    if ir.get("filters"):
        return "filter"
    if ir.get("time_grain") or any("date" in d or "month" in d for d in ir.get("dimensions", [])):
        return "time"
    if ir.get("dimensions"):
        return "top_n" if ir.get("sort") and (ir.get("limit") or 1000) <= 20 else "group"
    return "aggregation"


def export(ws: str, dataset_id: str | None = None) -> list[dict]:
    """Accepted answer feedback as eval questions (the `evals/questions.json` shape). Held-out `split` is never
    assigned here: new cases start in `dev` and are promoted by hand."""
    out: list[dict] = []
    for fb in list_for(ws, dataset_id, triage="accepted"):
        if fb.kind != "answer" or fb.expected is None:
            continue
        e = fb.expected
        item: dict[str, Any] = {"id": f"fb_{fb.id}", "dataset": fb.dataset_name, "split": "dev",
                                "question": fb.question, "source": "feedback", "feedback_id": fb.id}
        if e.kind == "sql":
            item |= {"category": e.category or category_of(fb.snapshot), "reference_sql": e.sql}
        elif e.kind == "ambiguous":
            item |= {"category": "ambiguous", "readings": e.readings}
        else:
            item |= {"category": "unanswerable"}
        out.append(item)
    return out
