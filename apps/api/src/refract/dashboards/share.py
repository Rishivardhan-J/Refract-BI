"""Share links: the one unauthenticated read path. A link is a random 256-bit token (only its SHA-256 is stored)
that points at an immutable snapshot: a copy of the data file plus the spec and semantic layer as they were. Later
edits, cleaning, undo or refreshes never change what an existing link shows. Links expire and can be revoked."""
import hashlib
import secrets
import shutil
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import sqlalchemy as sa
from pydantic import BaseModel

from ..config import settings
from ..data import store as datasets
from ..data.semantic import SemanticLayer
from ..data.storage import storage
from ..db import session
from ..db.engine import now_iso
from ..db.models import ShareLinkRow
from ..spec import DashboardSpec
from . import store as dashboards


class ShareInfo(BaseModel):
    id: str
    dashboard_id: str
    created_at: str
    expires_at: str
    revoked: bool
    dashboard_version: int
    dataset_version: int


class Snapshot(BaseModel):
    title: str
    spec: DashboardSpec
    semantic: SemanticLayer
    profile: dict
    dataset_name: str


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _key(share_id: str) -> str:
    return f"shares/{share_id}/data.parquet"


def _info(r: ShareLinkRow) -> ShareInfo:
    return ShareInfo(id=r.id, dashboard_id=r.dashboard_id, created_at=r.created_at, expires_at=r.expires_at,
                     revoked=r.revoked_at is not None, dashboard_version=r.dashboard_version,
                     dataset_version=r.dataset_version)


def create(ws: str, dash_id: str, days: int | None = None) -> tuple[ShareInfo, str]:
    """Returns (info, token). The token is shown once; it cannot be recovered from the database."""
    dash = dashboards.get(ws, dash_id)
    ds = datasets.get(ws, dash.dataset_id)
    if ds is None:
        raise datasets.NotFound("dataset not found")
    days = max(1, min(days or settings.share_ttl_days, 365))
    share_id, token = uuid.uuid4().hex[:12], secrets.token_urlsafe(32)
    dst = storage.path_for(_key(share_id))
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(datasets.parquet_path(ds.id, ds.version), dst)
    snap = Snapshot(title=dash.spec.title, spec=dash.spec, semantic=ds.semantic,
                    profile=ds.profile.model_dump(mode="json", exclude={"sample_rows"}), dataset_name=ds.name)
    now = datetime.now(UTC)
    try:
        with session() as s:
            row = ShareLinkRow(id=share_id, workspace_id=ws, dashboard_id=dash.id, token_hash=_hash(token),
                               dashboard_version=dash.version, dataset_version=ds.version,
                               snapshot=snap.model_dump(mode="json"), parquet_key=_key(share_id),
                               created_at=now_iso(),
                               expires_at=(now + timedelta(days=days)).isoformat(timespec="seconds"))
            s.add(row)
            s.flush()
            info = _info(row)
    except Exception:
        shutil.rmtree(dst.parent, ignore_errors=True)
        raise
    return info, token


class Resolved(BaseModel):
    snapshot: Snapshot
    path: Path
    share_id: str
    dataset_version: int
    expires_at: str


def resolve(token: str) -> Resolved | None:
    """The snapshot behind a token, or None for unknown / expired / revoked (callers answer 404 for all three)."""
    if not token or len(token) > 100:
        return None
    with session() as s:
        row = s.scalar(sa.select(ShareLinkRow).where(ShareLinkRow.token_hash == _hash(token)))
        if row is None or row.revoked_at is not None:
            return None
        if datetime.fromisoformat(row.expires_at) <= datetime.now(UTC):
            return None
        path = storage.path_for(row.parquet_key)
        if not path.exists():
            return None
        return Resolved(snapshot=Snapshot.model_validate(row.snapshot), path=path, share_id=row.id,
                        dataset_version=row.dataset_version, expires_at=row.expires_at)


def list_for(ws: str, dash_id: str) -> list[ShareInfo]:
    dashboards.get(ws, dash_id)  # 404 on a foreign dashboard
    with session() as s:
        rows = s.scalars(sa.select(ShareLinkRow).where(ShareLinkRow.workspace_id == ws,
                                                       ShareLinkRow.dashboard_id == dash_id)
                         .order_by(ShareLinkRow.created_at.desc())).all()
        return [_info(r) for r in rows]


def revoke(ws: str, share_id: str) -> None:
    with session() as s:
        row = s.scalar(sa.select(ShareLinkRow).where(ShareLinkRow.id == share_id, ShareLinkRow.workspace_id == ws)) \
            if share_id.isalnum() else None
        if row is None:
            raise datasets.NotFound("share link not found")
        row.revoked_at = row.revoked_at or now_iso()
        key = row.parquet_key
    shutil.rmtree(storage.path_for(key).parent, ignore_errors=True)  # the snapshot is no longer reachable


def delete_files_for(ws: str, dash_id: str) -> None:
    with session() as s:
        keys = s.scalars(sa.select(ShareLinkRow.parquet_key).where(ShareLinkRow.workspace_id == ws,
                                                                   ShareLinkRow.dashboard_id == dash_id)).all()
    for k in keys:
        shutil.rmtree(storage.path_for(k).parent, ignore_errors=True)
