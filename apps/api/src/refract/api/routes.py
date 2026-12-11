import asyncio
import json
import tempfile
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field, ValidationError, model_validator
from sse_starlette.sse import EventSourceResponse

from .. import __version__
from ..agent import runs
from ..agent.cleaner import CleaningPlan, plan_cleaning
from ..agent.graph import run_ask
from ..agent.interpreter import Interpretation, llm_available
from ..analysis.run import run_why
from ..analysis.suggest import suggest
from ..data import store
from ..data.clean.ops import OpError
from ..data.ingest import IngestError
from ..samples import SAMPLES
from ..spec import DashboardSpec, QueryIR
from .auth import Principal, auth_mode, principal

router = APIRouter()


@router.get("/health")
def health() -> dict[str, object]:
    return {"status": "ok", "version": __version__, "llm": llm_available(), "auth": auth_mode()}


@router.post("/spec/validate")
def validate_spec(payload: dict, _: Principal = Depends(principal)) -> dict[str, bool]:
    """Validate a dashboard spec; the client uses this for round-trip checks."""
    try:
        DashboardSpec.model_validate(payload)
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=e.errors(include_url=False)) from e
    return {"valid": True}


def _summary(ds: store.Dataset) -> dict:
    return {"id": ds.id, "name": ds.name, "rows": ds.profile.row_count, "columns": len(ds.profile.columns)}


@router.post("/datasets", status_code=201)
async def upload_dataset(file: Annotated[UploadFile, File()], p: Principal = Depends(principal)) -> store.Dataset:
    raw = await file.read()
    try:
        return await asyncio.to_thread(store.create_from_upload, p.workspace_id, raw, file.filename or "data.csv")
    except IngestError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/datasets/sample/{name}", status_code=201)
async def load_sample(name: str, p: Principal = Depends(principal)) -> store.Dataset:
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
def list_datasets(p: Principal = Depends(principal)) -> list[dict]:
    return [_summary(d) for d in store.list_all(p.workspace_id)]


@router.get("/datasets/{ds_id}")
def get_dataset(ds_id: str, p: Principal = Depends(principal)) -> store.Dataset:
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
async def clean_plan(ds_id: str, p: Principal = Depends(principal)) -> CleaningPlan:
    ds = store.get(p.workspace_id, ds_id)
    if ds is None:
        raise HTTPException(status_code=404, detail="dataset not found")
    return await asyncio.to_thread(plan_cleaning, ds)


class ApplyBody(BaseModel):
    base_version: int = Field(ge=0)
    ops: list[dict] = Field(min_length=1, max_length=50)


@router.post("/datasets/{ds_id}/clean/apply")
async def clean_apply(ds_id: str, body: ApplyBody, p: Principal = Depends(principal)) -> store.Dataset:
    return await asyncio.to_thread(_guard, store.apply_ops, p.workspace_id, ds_id, body.ops, body.base_version)


@router.post("/datasets/{ds_id}/undo")
async def undo_dataset(ds_id: str, p: Principal = Depends(principal)) -> store.Dataset:
    return await asyncio.to_thread(_guard, store.undo, p.workspace_id, ds_id)


@router.post("/datasets/{ds_id}/redo")
async def redo_dataset(ds_id: str, p: Principal = Depends(principal)) -> store.Dataset:
    return await asyncio.to_thread(_guard, store.redo, p.workspace_id, ds_id)


@router.get("/datasets/{ds_id}/recipe")
def get_recipe(ds_id: str, p: Principal = Depends(principal)) -> store.Recipe:
    ds = store.get(p.workspace_id, ds_id)
    if ds is None:
        raise HTTPException(status_code=404, detail="dataset not found")
    return store.recipe(ds)


@router.post("/datasets/{ds_id}/refresh")
async def refresh_dataset(ds_id: str, file: Annotated[UploadFile, File()], p: Principal = Depends(principal)) -> dict:
    """Replay the recipe on a new export. 409 with the report if the data contract is broken."""
    raw = await file.read()
    ds, report = await asyncio.to_thread(_guard, store.refresh, p.workspace_id, ds_id, raw, file.filename or "data.csv")
    if ds is None:
        raise HTTPException(status_code=409, detail=report.model_dump())
    return {"dataset": ds.model_dump(), "report": report.model_dump()}


class AskBody(BaseModel):
    question: str = Field(min_length=2, max_length=500)


@router.post("/datasets/{ds_id}/ask", status_code=202)
async def ask(ds_id: str, body: AskBody, p: Principal = Depends(principal)) -> dict[str, str]:
    ds = store.get(p.workspace_id, ds_id)
    if ds is None:
        raise HTTPException(status_code=404, detail="dataset not found")
    run = runs.create(p.workspace_id, ds_id, body.question.strip())
    asyncio.get_running_loop().run_in_executor(None, run_ask, ds, run)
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
    run = runs.create(ws, ds.id, (q or "")[:500])
    asyncio.get_running_loop().run_in_executor(None, run_why, ds, run, body.ir, body.point, body.periods)
    return run.id


@router.post("/datasets/{ds_id}/why", status_code=202)
async def why(ds_id: str, body: WhyBody, p: Principal = Depends(principal)) -> dict[str, str]:
    """Explain what drove the change in a metric between two periods (a run; follow it on /runs/{id}/events)."""
    ds = store.get(p.workspace_id, ds_id)
    if ds is None:
        raise HTTPException(status_code=404, detail="dataset not found")
    return {"run_id": start_why(p.workspace_id, ds, body)}


@router.get("/datasets/{ds_id}/suggestions")
async def suggestions(ds_id: str, p: Principal = Depends(principal)) -> list[dict]:
    ds = store.get(p.workspace_id, ds_id)
    if ds is None:
        raise HTTPException(status_code=404, detail="dataset not found")
    out = await asyncio.to_thread(suggest, ds.semantic, ds.profile, store.parquet_path(ds.id, ds.version))
    return [s.model_dump() for s in out]


class ChooseBody(BaseModel):
    index: int = Field(ge=0, le=2)


@router.post("/runs/{run_id}/choose", status_code=202)
async def choose_reading(run_id: str, body: ChooseBody, p: Principal = Depends(principal)) -> dict[str, str]:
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
    new = runs.create(p.workspace_id, ds.id, run.question)
    asyncio.get_running_loop().run_in_executor(None, run_ask, ds, new, seeded)
    return {"run_id": new.id}


@router.get("/runs/{run_id}/events")
async def run_events(run_id: str, request: Request, p: Principal = Depends(principal)):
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
