"""Deleting data for real: a dataset, everything derived from it (versions, dashboards, shares, runs, feedback) and
its files. Also the sweeps that remove what nothing references any more."""
import logging
import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import sqlalchemy as sa

from ..config import settings
from ..db import session
from ..db.models import (
    DashboardRow,
    DatasetRow,
    DatasetVersionRow,
    FeedbackRow,
    LlmUsageRow,
    RunRow,
    ShareLinkRow,
)
from . import store
from .storage import storage

log = logging.getLogger(__name__)
GRACE_S = 3600  # files younger than this are never treated as orphans (a write may be in flight)


def delete_dataset(ws: str, ds_id: str) -> dict[str, int]:
    """Remove the dataset, its dashboards, share links (and their snapshot files), runs, feedback and Parquet files.
    404-style `store.NotFound` for an id that isn't this workspace's."""
    if not ds_id.isalnum():
        raise store.NotFound("dataset not found")
    with store._locked(ds_id), session() as s:
        row = s.scalar(sa.select(DatasetRow).where(DatasetRow.id == ds_id, DatasetRow.workspace_id == ws))
        if row is None:
            raise store.NotFound("dataset not found")
        dash_ids = s.scalars(sa.select(DashboardRow.id).where(DashboardRow.dataset_id == ds_id)).all()
        share_keys = s.scalars(sa.select(ShareLinkRow.parquet_key).where(
            ShareLinkRow.dashboard_id.in_(dash_ids))).all() if dash_ids else []
        counts = {
            "dashboards": len(dash_ids), "shares": len(share_keys),
            "runs": s.execute(sa.delete(RunRow).where(RunRow.dataset_id == ds_id,
                                                      RunRow.workspace_id == ws)).rowcount,
            "feedback": s.execute(sa.delete(FeedbackRow).where(FeedbackRow.dataset_id == ds_id,
                                                               FeedbackRow.workspace_id == ws)).rowcount,
        }
        if dash_ids:
            s.execute(sa.delete(ShareLinkRow).where(ShareLinkRow.dashboard_id.in_(dash_ids)))
        s.execute(sa.delete(DashboardRow).where(DashboardRow.dataset_id == ds_id))  # versions cascade
        s.execute(sa.delete(DatasetVersionRow).where(DatasetVersionRow.dataset_id == ds_id))
        s.delete(row)
    for k in share_keys:
        shutil.rmtree(storage.path_for(k).parent, ignore_errors=True)
    shutil.rmtree(store._dir(ds_id), ignore_errors=True)
    from ..dashboards import query as query_mod

    query_mod.clear_cache()
    log.info("dataset deleted", extra={"dataset_id": ds_id, **counts})
    return counts


def _age_s(p: Path) -> float:
    try:
        return time.time() - p.stat().st_mtime
    except OSError:
        return 0.0


def sweep(dry_run: bool = False, orphan_dirs: bool | None = None) -> dict[str, int]:
    """One maintenance pass. Safe to run any time and on several machines (each step re-checks the database).

    `orphan_dirs` (default `REFRACT_GC_ORPHAN_DIRS`, off): also remove whole dataset/share directories that the database
    knows nothing about. Off by default because the *same* symptom appears when the app is pointed at a different
    database than the data directory belongs to (say, after switching SQLite -> Postgres): those files are someone's data.
    Stray version files inside datasets the database does know about are always cleaned (and `.stage/` dirs, expired data)."""
    if orphan_dirs is None:
        orphan_dirs = settings.gc_orphan_dirs
    now = datetime.now(UTC)
    now_s = now.isoformat(timespec="seconds")
    out = {"expired_datasets": 0, "dead_share_files": 0, "stage_dirs": 0, "orphan_files": 0, "old_runs": 0,
           "old_usage": 0, "unknown_dirs_kept": 0}
    root = storage.root if hasattr(storage, "root") else Path(settings.data_dir)  # type: ignore[attr-defined]

    with session() as s:
        expired = s.execute(sa.select(DatasetRow.workspace_id, DatasetRow.id).where(
            DatasetRow.expires_at.is_not(None), DatasetRow.expires_at < now_s)).all()
    for ws, ds_id in expired:
        out["expired_datasets"] += 1
        if not dry_run:
            try:
                delete_dataset(ws, ds_id)
            except store.NotFound:
                pass

    with session() as s:
        dead = s.scalars(sa.select(ShareLinkRow.parquet_key).where(
            sa.or_(ShareLinkRow.revoked_at.is_not(None), ShareLinkRow.expires_at < now_s))).all()
        live_ids = set(s.scalars(sa.select(ShareLinkRow.id)).all())
        ds_ids = set(s.scalars(sa.select(DatasetRow.id)).all())
        version_keys = set(s.scalars(sa.select(DatasetVersionRow.parquet_key)).all())
    for k in dead:
        d = storage.path_for(k).parent
        if d.exists():
            out["dead_share_files"] += 1
            if not dry_run:
                shutil.rmtree(d, ignore_errors=True)

    shares_dir = root / "shares"
    if shares_dir.exists():
        for d in shares_dir.iterdir():
            if d.is_dir() and d.name not in live_ids and _age_s(d) > GRACE_S:
                if not orphan_dirs:
                    out["unknown_dirs_kept"] += 1
                    continue
                out["orphan_files"] += 1
                if not dry_run:
                    shutil.rmtree(d, ignore_errors=True)
    ds_dir = root / "datasets"
    if ds_dir.exists():
        for d in ds_dir.iterdir():
            if not d.is_dir():
                continue
            if d.name not in ds_ids:
                if _age_s(d) > GRACE_S:
                    if not orphan_dirs:
                        out["unknown_dirs_kept"] += 1
                    else:
                        out["orphan_files"] += 1
                        if not dry_run:
                            shutil.rmtree(d, ignore_errors=True)
                continue
            stage = d / ".stage"
            if stage.exists() and _age_s(stage) > GRACE_S:
                out["stage_dirs"] += 1
                if not dry_run:
                    shutil.rmtree(stage, ignore_errors=True)
            for f in d.glob("v*.parquet"):  # versions dropped by a redo-branch truncation or a failed write
                key = f"datasets/{d.name}/{f.name}"
                if key not in version_keys and _age_s(f) > GRACE_S:
                    out["orphan_files"] += 1
                    if not dry_run:
                        f.unlink(missing_ok=True)

    cutoff = (now - timedelta(days=settings.run_retention_days)).isoformat(timespec="seconds")
    with session() as s:
        n_runs = s.scalar(sa.select(sa.func.count()).select_from(RunRow).where(
            RunRow.created_at < cutoff, RunRow.status != "running")) or 0
        n_use = s.scalar(sa.select(sa.func.count()).select_from(LlmUsageRow).where(
            LlmUsageRow.created_at < cutoff)) or 0
        out["old_runs"], out["old_usage"] = n_runs, n_use
        if not dry_run:
            s.execute(sa.delete(RunRow).where(RunRow.created_at < cutoff, RunRow.status != "running"))
            s.execute(sa.delete(LlmUsageRow).where(LlmUsageRow.created_at < cutoff))
    if any(out.values()):
        log.info("maintenance sweep", extra={"dry_run": dry_run, **out})
    return out
