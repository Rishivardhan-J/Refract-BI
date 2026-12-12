"""Dashboard routes. Authenticated routes are scoped to the caller's workspace; `/share/*` is the single
unauthenticated, read-only surface and only ever touches an immutable snapshot."""
import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..config import settings
from ..dashboards import changes as changes_mod
from ..dashboards import edit as edit_mod
from ..dashboards import query as query_mod
from ..dashboards import share as share_mod
from ..dashboards import store as dash
from ..dashboards.filters import CrossFilter, FilterError, merge_filters
from ..data import store as datasets
from ..data.compiler import CompileError
from ..llm import budget
from ..sandbox.executor import SQLValidationError
from ..spec import DashboardSpec
from ..spec.patch import PatchError, parse_patches
from . import limits
from .auth import Principal

router = APIRouter()
public = APIRouter(dependencies=[Depends(limits.public_limited)])


def _guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except datasets.NotFound as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except datasets.VersionConflict as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except (datasets.StoreError, PatchError, FilterError, CompileError, SQLValidationError) as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


class CreateBody(BaseModel):
    dataset_id: str = Field(min_length=1, max_length=32)
    title: str = Field(default="Untitled dashboard", min_length=1, max_length=120)


class PatchBody(BaseModel):
    base_version: int = Field(ge=0)
    ops: list[dict] = Field(min_length=1, max_length=30)
    description: str = Field(default="Edited", max_length=255)


class QueryBody(BaseModel):
    filters: dict[str, Any] = Field(default_factory=dict, max_length=12)
    cross: list[CrossFilter] = Field(default_factory=list, max_length=8)


class EditBody(BaseModel):
    instruction: str = Field(min_length=2, max_length=400)
    base_version: int = Field(ge=0)
    apply: bool = True


class ShareBody(BaseModel):
    days: int | None = Field(default=None, ge=1, le=365)


@router.get("/dashboards")
def list_dashboards(dataset_id: str | None = None, p: Principal = limits.DEFAULT):
    return dash.list_for(p.workspace_id, dataset_id)


@router.post("/dashboards", status_code=201)
async def create_dashboard(body: CreateBody, p: Principal = limits.DEFAULT) -> dash.Dashboard:
    return await asyncio.to_thread(_guard, dash.create, p.workspace_id, body.dataset_id, body.title.strip())


@router.get("/dashboards/{dash_id}")
def get_dashboard(dash_id: str, p: Principal = limits.DEFAULT) -> dash.Dashboard:
    return _guard(dash.get, p.workspace_id, dash_id)


@router.delete("/dashboards/{dash_id}", status_code=204)
def delete_dashboard(dash_id: str, p: Principal = limits.DEFAULT) -> None:
    _guard(dash.delete, p.workspace_id, dash_id)


def _parse(ops: list[dict]):
    try:
        return parse_patches(ops)
    except PatchError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@router.post("/dashboards/{dash_id}/patch")
async def patch_dashboard(dash_id: str, body: PatchBody, p: Principal = limits.DEFAULT) -> dash.Dashboard:
    ops = _parse(body.ops)
    return await asyncio.to_thread(_guard, dash.patch, p.workspace_id, dash_id, body.base_version, ops,
                                   body.description)


@router.post("/dashboards/{dash_id}/undo")
async def undo_dashboard(dash_id: str, p: Principal = limits.DEFAULT) -> dash.Dashboard:
    return await asyncio.to_thread(_guard, dash.undo, p.workspace_id, dash_id)


@router.post("/dashboards/{dash_id}/redo")
async def redo_dashboard(dash_id: str, p: Principal = limits.DEFAULT) -> dash.Dashboard:
    return await asyncio.to_thread(_guard, dash.redo, p.workspace_id, dash_id)


def _evaluate(ws: str, dash_id: str, body: QueryBody) -> dict:
    d = dash.get(ws, dash_id)
    ds = datasets.get(ws, d.dataset_id)
    if ds is None:
        raise datasets.NotFound("dataset not found")
    path = datasets.parquet_path(ds.id, ds.version)
    tiles = query_mod.run_dashboard(d.spec, body.filters, body.cross, ds.semantic, ds.profile, path, ds.id)
    return {"dashboard_version": d.version, "dataset_version": ds.version, "tiles": tiles}


@router.post("/dashboards/{dash_id}/query")
async def query_dashboard(dash_id: str, body: QueryBody, p: Principal = limits.DEFAULT) -> dict:
    return await asyncio.to_thread(_guard, _evaluate, p.workspace_id, dash_id, body)


class TileWhyBody(QueryBody):
    point: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}")


@router.post("/dashboards/{dash_id}/tiles/{tile_id}/why", status_code=202)
async def tile_why(dash_id: str, tile_id: str, body: TileWhyBody,
                   p: Principal = limits.LLM) -> dict:
    """Explain a tile's metric with the dashboard's current filters merged in (the same merge the tile itself ran)."""
    from . import routes  # local import: routes imports analysis, which must not import this module

    def prepare():
        d = dash.get(p.workspace_id, dash_id)
        tile = next((t for t in d.spec.tiles if t.id == tile_id), None)
        if tile is None:
            raise datasets.NotFound("tile not found")
        ds = datasets.get(p.workspace_id, d.dataset_id)
        if ds is None:
            raise datasets.NotFound("dataset not found")
        ir, _ = merge_filters(tile.query, d.spec, body.filters, ds.semantic, body.cross, tile.id)
        return ds, ir, tile.question or tile.chart.title

    ds, ir, q = await asyncio.to_thread(_guard, prepare)
    wb = routes.WhyBody(ir=ir, point=body.point)
    return {"run_id": routes.start_why(p.workspace_id, ds, wb, question=f"Why did {q.lower()} change?" if q else None)}


def _values(ws: str, dash_id: str, field: str) -> dict:
    d = dash.get(ws, dash_id)
    ds = datasets.get(ws, d.dataset_id)
    if ds is None:
        raise datasets.NotFound("dataset not found")
    return query_mod.field_values(ds.semantic, datasets.parquet_path(ds.id, ds.version), field)


@router.get("/dashboards/{dash_id}/values/{field}")
async def filter_values(dash_id: str, field: str, p: Principal = limits.DEFAULT) -> dict:
    return await asyncio.to_thread(_guard, _values, p.workspace_id, dash_id, field)


def _edit(ws: str, dash_id: str, body: EditBody) -> dict:
    d = dash.get(ws, dash_id)
    layer = dash.layer_for(ws, d)
    plan = edit_mod.plan_edit(body.instruction, d.spec, layer)
    out: dict[str, Any] = {"plan": plan.model_dump(), "dashboard": None}
    if plan.kind == "patch" and body.apply:
        out["dashboard"] = dash.patch(ws, dash_id, body.base_version, parse_patches(plan.ops),
                                      plan.description).model_dump()
    return out


@router.post("/dashboards/{dash_id}/edit")
async def edit_dashboard(dash_id: str, body: EditBody, p: Principal = limits.LLM) -> dict:
    def run() -> dict:
        with budget(p.workspace_id, max_cost_usd=settings.llm_edit_budget_usd):
            return _guard(_edit, p.workspace_id, dash_id, body)

    return await asyncio.to_thread(run)


@router.get("/dashboards/{dash_id}/changes")
async def dashboard_changes(dash_id: str, p: Principal = limits.DEFAULT) -> changes_mod.Changes:
    return await asyncio.to_thread(_guard, changes_mod.compute, p.workspace_id, dash_id)


@router.post("/dashboards/{dash_id}/changes/seen")
async def dashboard_changes_seen(dash_id: str, p: Principal = limits.DEFAULT) -> dash.Dashboard:
    return await asyncio.to_thread(_guard, dash.mark_seen, p.workspace_id, dash_id)


@router.post("/dashboards/{dash_id}/share", status_code=201)
async def create_share(dash_id: str, body: ShareBody, p: Principal = limits.DEFAULT) -> dict:
    info, token = await asyncio.to_thread(_guard, share_mod.create, p.workspace_id, dash_id, body.days)
    return {"share": info.model_dump(), "token": token, "path": f"/s/{token}"}


@router.get("/dashboards/{dash_id}/shares")
def list_shares(dash_id: str, p: Principal = limits.DEFAULT) -> list[share_mod.ShareInfo]:
    return _guard(share_mod.list_for, p.workspace_id, dash_id)


@router.delete("/shares/{share_id}", status_code=204)
def revoke_share(share_id: str, p: Principal = limits.DEFAULT) -> None:
    _guard(share_mod.revoke, p.workspace_id, share_id)


# ------------------------------ public, read-only ------------------------------
def _resolve(token: str) -> share_mod.Resolved:
    limits.check(token[:16], "share_token")
    r = share_mod.resolve(token)
    if r is None:  # unknown, expired and revoked are indistinguishable on purpose
        raise HTTPException(status_code=404, detail="this link is not available")
    return r


@public.get("/share/{token}")
def open_share(token: str) -> dict:
    r = _resolve(token)
    s = r.snapshot
    return {"title": s.title, "spec": s.spec.model_dump(mode="json"), "dataset_name": s.dataset_name,
            "data_version": r.dataset_version, "expires_at": r.expires_at, "read_only": True,
            "dimensions": [{"name": d.name, "kind": d.kind} for d in s.semantic.dimensions]}


@public.post("/share/{token}/query")
async def query_share(token: str, body: QueryBody) -> dict:
    r = _resolve(token)
    s = r.snapshot
    from ..data.profile import DatasetProfile

    # A public viewer may slice only by what the owner put on the dashboard (grouping fields and filter fields), not
    # by any column of the underlying data: otherwise aggregates could be re-cut into views the owner never showed.
    allowed = {f.field for f in s.spec.filters} | {d for t in s.spec.tiles for d in t.query.dimensions}
    bad = [c.field for c in body.cross if c.field not in allowed]
    if bad:
        raise HTTPException(status_code=422, detail=f"cannot filter by '{bad[0]}' on a shared dashboard")

    profile = DatasetProfile.model_validate({**s.profile, "sample_rows": []})
    tiles = await asyncio.to_thread(_guard, query_mod.run_dashboard, s.spec, body.filters, body.cross, s.semantic,
                                    profile, r.path, f"share:{r.share_id}")
    return {"dataset_version": r.dataset_version, "tiles": tiles}


@public.get("/share/{token}/values/{field}")
async def share_values(token: str, field: str) -> dict:
    r = _resolve(token)
    if field not in {f.field for f in r.snapshot.spec.filters}:  # only what the dashboard itself filters on
        raise HTTPException(status_code=404, detail="no such filter")
    return await asyncio.to_thread(_guard, query_mod.field_values, r.snapshot.semantic, r.path, field)


__all__ = ["DashboardSpec", "public", "router"]
