import asyncio
import json
import tempfile
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field, ValidationError
from sse_starlette.sse import EventSourceResponse

from .. import __version__
from ..agent import runs
from ..agent.cleaner import CleaningPlan, plan_cleaning
from ..agent.graph import run_ask
from ..agent.interpreter import Interpretation, llm_available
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
