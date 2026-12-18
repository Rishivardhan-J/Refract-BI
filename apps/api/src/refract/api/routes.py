import asyncio
import json
import tempfile
from datetime import date
from pathlib import Path
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field, ValidationError, model_validator
from sse_starlette.sse import EventSourceResponse

from .. import __version__
from ..agent import dispatch, runs
from ..agent.cleaner import CleaningPlan, plan_cleaning
from ..agent.interpreter import Interpretation, llm_available
from ..analysis.suggest import suggest
from ..config import settings
from ..data import lifecycle, store
from ..data.clean.ops import OpError
from ..data.ingest import IngestError
from ..llm import budget
from ..samples import SAMPLE_INFO, SAMPLES
from ..sandbox.executor import sandbox_ready
from ..spec import DashboardSpec, QueryIR
from . import limits
from .auth import Principal, auth_mode

router = APIRouter()


@router.get("/health")
def health() -> dict[str, object]:
    """Liveness: the process is up. Cheap and unauthenticated; `/ready` checks the things a request depends on."""
    return {"status": "ok", "version": __version__, "llm": llm_available(), "auth": auth_mode()}


@router.get("/ready")
def ready() -> dict[str, object]:
    checks: dict[str, bool] = {}
    try:
        from ..db import session as db_session

        with db_session() as s:
            s.execute(sa.text("SELECT 1"))
        checks["database"] = True
    except Exception:
        checks["database"] = False
    try:
        root = Path(settings.data_dir)
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=root):
            pass
        checks["storage"] = True
    except OSError:
        checks["storage"] = False
    checks["sandbox"] = sandbox_ready()
    ok = all(checks.values())
    if not ok:
        raise HTTPException(status_code=503, detail={"status": "unavailable", "checks": checks})
    return {"status": "ready", "checks": checks}


@router.post("/spec/validate")
def validate_spec(payload: dict, _: Principal = limits.DEFAULT) -> dict[str, bool]:
    """Validate a dashboard spec; the client uses this for round-trip checks."""
    try:
        DashboardSpec.model_validate(payload)
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=e.errors(include_url=False)) from e
    return {"valid": True}


def _summary(ds: store.Dataset) -> dict:
    return {"id": ds.id, "name": ds.name, "rows": ds.profile.row_count, "columns": len(ds.profile.columns)}


@router.post("/datasets", status_code=201)
async def upload_dataset(file: Annotated[UploadFile, File()],
                         p: Principal = limits.UPLOAD) -> store.Dataset:
    try:
        raw = await limits.read_upload(file)
        return await asyncio.to_thread(store.create_from_upload, p.workspace_id, raw, file.filename or "data.csv")
    except IngestError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


class PrivacyBody(BaseModel):
    column: str = Field(min_length=1, max_length=200)
    share_examples: bool


@router.patch("/datasets/{ds_id}/privacy")
async def set_privacy(ds_id: str, body: PrivacyBody, p: Principal = limits.DEFAULT) -> store.Dataset:
    """Allow (or stop) sending example values of one column to the AI. Personal-data columns default to off."""
    return await asyncio.to_thread(_guard, store.set_privacy, p.workspace_id, ds_id, body.column, body.share_examples)


@router.delete("/datasets/{ds_id}")
async def delete_dataset(ds_id: str, p: Principal = limits.DEFAULT) -> dict[str, int]:
    """Delete the dataset and everything derived from it: versions, dashboards, share links, runs, feedback, files."""
    return await asyncio.to_thread(_guard, lifecycle.delete_dataset, p.workspace_id, ds_id)


@router.get("/samples")
def list_samples() -> list[dict[str, object]]:
    """The sample datasets for the first screen (static, so cheap and unauthenticated-safe, but it follows the same auth)."""
    return [{"name": n, **SAMPLE_INFO[n]} for n in SAMPLE_INFO if n in SAMPLES]


@router.post("/datasets/sample/{name}", status_code=201)
async def load_sample(name: str, p: Principal = limits.DEFAULT) -> store.Dataset:
    fn = SAMPLES.get(name)
    if fn is None:
        raise HTTPException(status_code=404, detail="unknown sample")

    p_ = p

    def make() -> store.Dataset:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / f"{name}.parquet"
            fn().write_parquet(path)
            return store.create_from_parquet(p_.workspace_id, path, name)

    return await asyncio.to_thread(make)


@router.get("/datasets")
def list_datasets(p: Principal = limits.DEFAULT) -> list[dict]:
    return [_summary(d) for d in store.list_all(p.workspace_id)]


@router.get("/datasets/{ds_id}")
def get_dataset(ds_id: str, p: Principal = limits.DEFAULT) -> store.Dataset:
    ds = store.get(p.workspace_id, ds_id)
    if ds is None:
        raise HTTPException(status_code=404, detail="dataset not found")
    return ds


def _guard(fn, *a):
    """Run a dataset operation, translating store/op errors into HTTP errors."""
    try:
        return fn(*a)
    except store.NotFound as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except store.VersionConflict as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except (store.StoreError, OpError) as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except IngestError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/datasets/{ds_id}/clean/plan")
async def clean_plan(ds_id: str, p: Principal = limits.LLM) -> CleaningPlan:
    ds = store.get(p.workspace_id, ds_id)
    if ds is None:
        raise HTTPException(status_code=404, detail="dataset not found")

    def plan() -> CleaningPlan:
        with budget(p.workspace_id):
            return plan_cleaning(ds)

    return await asyncio.to_thread(plan)


class ApplyBody(BaseModel):
    base_version: int = Field(ge=0)
    ops: list[dict] = Field(min_length=1, max_length=50)


@router.post("/datasets/{ds_id}/clean/apply")
async def clean_apply(ds_id: str, body: ApplyBody, p: Principal = limits.DEFAULT) -> store.Dataset:
    return await asyncio.to_thread(_guard, store.apply_ops, p.workspace_id, ds_id, body.ops, body.base_version)


@router.post("/datasets/{ds_id}/undo")
async def undo_dataset(ds_id: str, p: Principal = limits.DEFAULT) -> store.Dataset:
    return await asyncio.to_thread(_guard, store.undo, p.workspace_id, ds_id)


@router.post("/datasets/{ds_id}/redo")
async def redo_dataset(ds_id: str, p: Principal = limits.DEFAULT) -> store.Dataset:
    return await asyncio.to_thread(_guard, store.redo, p.workspace_id, ds_id)


@router.get("/datasets/{ds_id}/recipe")
def get_recipe(ds_id: str, p: Principal = limits.DEFAULT) -> store.Recipe:
    ds = store.get(p.workspace_id, ds_id)
    if ds is None:
        raise HTTPException(status_code=404, detail="dataset not found")
    return store.recipe(ds)


@router.post("/datasets/{ds_id}/refresh")
async def refresh_dataset(ds_id: str, file: Annotated[UploadFile, File()],
                          p: Principal = limits.UPLOAD) -> dict:
    """Replay the recipe on a new export. 409 with the report if the data contract is broken."""
    try:
        raw = await limits.read_upload(file)
    except IngestError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    ds, report = await asyncio.to_thread(_guard, store.refresh, p.workspace_id, ds_id, raw, file.filename or "data.csv")
    if ds is None:
        raise HTTPException(status_code=409, detail=report.model_dump())
    return {"dataset": ds.model_dump(), "report": report.model_dump()}


def _capacity(ws: str) -> None:
    try:
        runs.check_capacity(ws)
    except runs.TooManyRuns as e:
        raise HTTPException(status_code=429, detail=str(e), headers={"Retry-After": "5"}) from e


class AskBody(BaseModel):
    question: str = Field(min_length=2, max_length=500)


@router.post("/datasets/{ds_id}/ask", status_code=202)
async def ask(ds_id: str, body: AskBody, p: Principal = limits.LLM) -> dict[str, str]:
    ds = store.get(p.workspace_id, ds_id)
    if ds is None:
        raise HTTPException(status_code=404, detail="dataset not found")
    _capacity(p.workspace_id)
    run = runs.create(p.workspace_id, ds_id, body.question.strip(), request=dispatch.ask_request(None))
    dispatch.start_ask(ds, run)
    return {"run_id": run.id}


class WhyBody(BaseModel):
    question: str | None = Field(default=None, min_length=2, max_length=500)
    ir: QueryIR | None = None  # the answer being explained (Why? button); otherwise the question names the metric
    point: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}")  # a clicked time bucket
    periods: dict[str, str] | None = None  # current_start/current_end/previous_start/previous_end (ISO dates)

    @model_validator(mode="after")
    def _need_something(self):
        if self.ir is None and not self.question:
            raise ValueError("send a question or the query to explain")
        if self.periods is not None:
            keys = {"current_start", "current_end", "previous_start", "previous_end"}
            if set(self.periods) != keys:
                raise ValueError("periods needs " + ", ".join(sorted(keys)))
            for v in self.periods.values():
                date.fromisoformat(v)
        return self


def start_why(ws: str, ds: store.Dataset, body: WhyBody, question: str | None = None) -> str:
    """Create a run that explains a change; returns its id. Shared with the dashboard tile route."""
    layer = ds.semantic
    q = question or body.question
    if q is None and body.ir is not None:
        m = layer.metric(body.ir.metrics[0])
        q = f"Why did {(m.label if m else body.ir.metrics[0]).lower()} change?"
    _capacity(ws)
    run = runs.create(ws, ds.id, (q or "")[:500], kind="why",
                      request=dispatch.why_request(body.ir, body.point, body.periods))
    dispatch.start_why(ds, run, body.ir, body.point, body.periods)
    return run.id


@router.post("/datasets/{ds_id}/why", status_code=202)
async def why(ds_id: str, body: WhyBody, p: Principal = limits.LLM) -> dict[str, str]:
    """Explain what drove the change in a metric between two periods (a run; follow it on /runs/{id}/events)."""
    ds = store.get(p.workspace_id, ds_id)
    if ds is None:
        raise HTTPException(status_code=404, detail="dataset not found")
    return {"run_id": start_why(p.workspace_id, ds, body)}


@router.get("/datasets/{ds_id}/suggestions")
async def suggestions(ds_id: str, p: Principal = limits.DEFAULT) -> list[dict]:
    ds = store.get(p.workspace_id, ds_id)
    if ds is None:
        raise HTTPException(status_code=404, detail="dataset not found")
    out = await asyncio.to_thread(suggest, ds.semantic, ds.profile, store.parquet_path(ds.id, ds.version))
    return [s.model_dump() for s in out]


class ChooseBody(BaseModel):
    index: int = Field(ge=0, le=2)


@router.post("/runs/{run_id}/choose", status_code=202)
async def choose_reading(run_id: str, body: ChooseBody,
                         p: Principal = limits.LLM) -> dict[str, str]:
    """The user picked one reading from the refraction view: remember it and answer with it."""
    run = runs.get(p.workspace_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    if not run.candidates:
        raise HTTPException(status_code=409, detail="this run has no readings to choose from")
    if body.index >= len(run.candidates):
        raise HTTPException(status_code=422, detail="no such reading")
    cand = run.candidates[body.index]
    ir = QueryIR.model_validate(cand["ir"])
    ds = store.remember_choice(p.workspace_id, run.dataset_id, run.question, ir, cand.get("mark_hint"), run.ambiguous_term)
    if ds is None:
        raise HTTPException(status_code=404, detail="dataset not found")
    seeded = Interpretation(
        ir=ir, mark_hint=cand.get("mark_hint"), confidence=1.0, source="you chose", label=cand["label"],
        assumptions=[f"You chose: {cand['label']}", *cand.get("assumptions", [])])
    _capacity(p.workspace_id)
    new = runs.create(p.workspace_id, ds.id, run.question, request=dispatch.ask_request(seeded))
    dispatch.start_ask(ds, new, seeded)
    return {"run_id": new.id}


@router.get("/runs/{run_id}/events")
async def run_events(run_id: str, request: Request, p: Principal = limits.DEFAULT):
    run = runs.get(p.workspace_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    try:
        last = int(request.headers.get("last-event-id", "0"))
    except ValueError:
        last = 0

    async def gen():
        async for ev in runs.stream(run, last):
            if await request.is_disconnected():
                return
            yield {"id": str(ev.id), "event": ev.type, "data": json.dumps(ev.data, default=str)}

    return EventSourceResponse(gen())
