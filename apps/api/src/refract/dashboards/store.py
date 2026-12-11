"""Dashboard persistence. A dashboard is a head pointer over immutable spec versions (same model as dataset history):
every edit appends a version, undo/redo move the pointer, and a new edit after an undo drops the redo branch."""
import threading
import uuid
from contextlib import contextmanager

import sqlalchemy as sa
from pydantic import BaseModel

from ..data import store as datasets
from ..data.semantic import SemanticLayer
from ..db import ensure_workspace, session
from ..db.engine import advisory_lock, now_iso
from ..db.models import DashboardRow, DashboardVersionRow
from ..spec import DashboardSpec
from ..spec.patch import PatchError, SpecPatch, apply_patches


class DashboardNotFound(datasets.NotFound):
    pass


class Dashboard(BaseModel):
    id: str
    dataset_id: str
    title: str
    version: int  # head
    spec: DashboardSpec
    seen_dataset_version: int
    can_undo: bool
    can_redo: bool
    description: str  # what the head version changed
    created_at: str
    updated_at: str


class DashboardSummary(BaseModel):
    id: str
    dataset_id: str
    title: str
    tiles: int
    updated_at: str


_LOCK = threading.RLock()


@contextmanager
def _locked(dash_id: str):
    with _LOCK, advisory_lock(f"dashboard:{dash_id}"):
        yield


def _load(s, row: DashboardRow) -> Dashboard:
    count = s.scalar(sa.select(sa.func.count()).select_from(DashboardVersionRow)
                     .where(DashboardVersionRow.dashboard_id == row.id))
    head = s.get(DashboardVersionRow, (row.id, row.version))
    return Dashboard(id=row.id, dataset_id=row.dataset_id, title=row.title, version=row.version,
                     spec=DashboardSpec.model_validate(head.spec), seen_dataset_version=row.seen_dataset_version,
                     can_undo=row.version > 0, can_redo=row.version + 1 < count, description=head.description,
                     created_at=row.created_at, updated_at=row.updated_at)


def _row(s, ws: str, dash_id: str) -> DashboardRow:
    row = s.scalar(sa.select(DashboardRow).where(DashboardRow.id == dash_id, DashboardRow.workspace_id == ws)) \
        if dash_id.isalnum() else None
    if row is None:
        raise DashboardNotFound("dashboard not found")
    return row


def create(ws: str, dataset_id: str, title: str, spec: DashboardSpec | None = None) -> Dashboard:
    ds = datasets.get(ws, dataset_id)
    if ds is None:
        raise datasets.NotFound("dataset not found")
    spec = (spec or DashboardSpec(title=title)).model_copy(update={"title": title})
    ensure_workspace(ws)
    dash_id, now = uuid.uuid4().hex[:12], now_iso()
    with session() as s:
        s.add(DashboardRow(id=dash_id, workspace_id=ws, dataset_id=dataset_id, title=title, version=0,
                           seen_dataset_version=ds.version, created_at=now, updated_at=now))
        s.flush()
        s.add(DashboardVersionRow(dashboard_id=dash_id, version=0, spec=spec.model_dump(mode="json"),
                                  description="Created", created_at=now))
    return get(ws, dash_id)  # type: ignore[return-value]


def get(ws: str, dash_id: str) -> Dashboard:
    with session() as s:
        return _load(s, _row(s, ws, dash_id))


def list_for(ws: str, dataset_id: str | None = None) -> list[DashboardSummary]:
    with session() as s:
        q = sa.select(DashboardRow).where(DashboardRow.workspace_id == ws)
        if dataset_id:
            q = q.where(DashboardRow.dataset_id == dataset_id)
        out = []
        for r in s.scalars(q.order_by(DashboardRow.updated_at.desc())):
            head = s.get(DashboardVersionRow, (r.id, r.version))
            out.append(DashboardSummary(id=r.id, dataset_id=r.dataset_id, title=r.title,
                                        tiles=len(head.spec.get("tiles", [])), updated_at=r.updated_at))
        return out


def layer_for(ws: str, dash: Dashboard) -> SemanticLayer:
    ds = datasets.get(ws, dash.dataset_id)
    if ds is None:
        raise datasets.NotFound("dataset not found")
    return ds.semantic


def patch(ws: str, dash_id: str, base_version: int, ops: list[SpecPatch], description: str) -> Dashboard:
    """Apply patches as one new version. A stale `base_version` is refused (409) so two editors can't silently clobber
    each other; a patch that would produce an invalid spec changes nothing."""
    with _locked(dash_id):
        with session() as s:
            row = _row(s, ws, dash_id)
            if row.version != base_version:
                raise datasets.VersionConflict(f"dashboard is at v{row.version}, not v{base_version}: reload")
            head = s.get(DashboardVersionRow, (row.id, row.version))
            old = DashboardSpec.model_validate(head.spec)
            dataset_id = row.dataset_id
        ds = datasets.get(ws, dataset_id)
        if ds is None:
            raise datasets.NotFound("dataset not found")
        try:
            new = apply_patches(old, ops, ds.semantic)
        except PatchError as e:
            raise datasets.StoreError(str(e)) from e
        if new == old:
            return get(ws, dash_id)
        with session() as s:
            row = _row(s, ws, dash_id)
            s.execute(sa.delete(DashboardVersionRow).where(DashboardVersionRow.dashboard_id == row.id,
                                                           DashboardVersionRow.version > row.version))
            row.version += 1
            row.title, row.updated_at = new.title, now_iso()
            s.add(DashboardVersionRow(dashboard_id=row.id, version=row.version, spec=new.model_dump(mode="json"),
                                      description=(description or "Edited")[:255], created_at=row.updated_at))
        return get(ws, dash_id)


def _move(ws: str, dash_id: str, delta: int) -> Dashboard:
    with _locked(dash_id):
        with session() as s:
            row = _row(s, ws, dash_id)
            count = s.scalar(sa.select(sa.func.count()).select_from(DashboardVersionRow)
                             .where(DashboardVersionRow.dashboard_id == row.id))
            nv = row.version + delta
            if nv < 0 or nv >= count:
                raise datasets.StoreError("nothing to undo" if delta < 0 else "nothing to redo")
            row.version = nv
            row.title = s.get(DashboardVersionRow, (row.id, nv)).spec["title"]
            row.updated_at = now_iso()
        return get(ws, dash_id)


def undo(ws: str, dash_id: str) -> Dashboard:
    return _move(ws, dash_id, -1)


def redo(ws: str, dash_id: str) -> Dashboard:
    return _move(ws, dash_id, 1)


def mark_seen(ws: str, dash_id: str) -> Dashboard:
    """The user acknowledged the data changes: future 'what changed' diffs start from the dataset's current version."""
    with session() as s:
        row = _row(s, ws, dash_id)
        ds = datasets.get(ws, row.dataset_id)
        row.seen_dataset_version = ds.version if ds else row.seen_dataset_version
    return get(ws, dash_id)


def delete(ws: str, dash_id: str) -> None:
    from . import share

    share.delete_files_for(ws, dash_id)
    with session() as s:
        s.delete(_row(s, ws, dash_id))
