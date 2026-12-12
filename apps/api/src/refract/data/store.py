"""Dataset store: metadata in the relational DB (Postgres/SQLite), Parquet behind the `Storage` seam.

Every public function takes the caller's workspace id first and only ever sees that workspace's datasets; a foreign
id behaves exactly like a missing one. Nothing is edited in place: each change is a new version."""
import shutil
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

import sqlalchemy as sa
from pydantic import BaseModel, Field, model_validator

from ..config import settings
from ..db import ensure_workspace, session
from ..db.engine import advisory_lock, now_iso
from ..db.models import DatasetRow, DatasetVersionRow
from .clean.ops import OpError, parse_op, read_schema, run_op
from .compiler import compile_ir
from .duck import locked_connection, quote_literal
from .ingest import ingest_bytes, table_name
from .profile import DatasetProfile, profile_parquet
from .semantic import SemanticLayer, apply_privacy, infer_semantic_layer
from .storage import dataset_key, storage


class StoreError(ValueError):
    """A dataset operation was refused (bad request)."""


class NotFound(StoreError):
    pass


class VersionConflict(StoreError):
    pass


class ContractCheck(BaseModel):
    name: str
    status: Literal["pass", "warn", "fail"]
    detail: str


class OpReport(BaseModel):
    description: str
    affected_rows: int


class RefreshReport(BaseModel):
    ok: bool
    filename: str
    checks: list[ContractCheck]
    ops: list[OpReport] = []
    rows_before: int = 0
    rows_after: int = 0


class HistoryEntry(BaseModel):
    """Entry i produced `v{i}.parquet`. Every change to a dataset is one of these: nothing is edited in place."""

    version: int
    kind: Literal["upload", "op", "refresh"]
    description: str
    op: dict | None = None
    affected_rows: int = 0
    row_count: int = 0
    created_at: str = ""
    raw_schema: list[tuple[str, str]] = []  # upload/refresh: the data contract as it arrived
    raw_rows: int = 0
    filename: str | None = None
    report: RefreshReport | None = None


_now = now_iso


class Dataset(BaseModel):
    id: str
    name: str
    table: str
    version: int = 0  # head: which entry of `history` is live
    profile: DatasetProfile
    semantic: SemanticLayer
    history: list[HistoryEntry] = []
    expires_at: str | None = None  # uploads expire (REFRACT_DATASET_TTL_DAYS); None = kept until deleted
    privacy: dict[str, bool] = {}  # column -> owner allows example values to be sent to the AI (True) or not (False)
    workspace_id: str = Field(default="", exclude=True)  # never serialised to clients

    @model_validator(mode="after")
    def _ensure_history(self) -> "Dataset":
        if not self.history:
            self.history = [HistoryEntry(version=0, kind="upload", description="Original upload",
                                         row_count=self.profile.row_count, created_at=_now())]
        return self


def parquet_path(ds_id: str, version: int = 0) -> Path:
    return storage.path_for(dataset_key(ds_id, version))


def _dir(ds_id: str) -> Path:
    return parquet_path(ds_id).parent


# ------------------------------ persistence ------------------------------
def _load(s, row: DatasetRow) -> Dataset:
    entries = s.scalars(sa.select(DatasetVersionRow.entry).where(DatasetVersionRow.dataset_id == row.id)
                        .order_by(DatasetVersionRow.version)).all()
    prof = s.scalar(sa.select(DatasetVersionRow.profile).where(DatasetVersionRow.dataset_id == row.id,
                                                              DatasetVersionRow.version == row.version))
    profile = DatasetProfile.model_validate(prof) if prof else profile_parquet(parquet_path(row.id, row.version))
    return Dataset(id=row.id, name=row.name, table=row.table_name, version=row.version, profile=profile,
                   semantic=SemanticLayer.model_validate(row.semantic),
                   history=[HistoryEntry.model_validate(e) for e in entries], workspace_id=row.workspace_id,
                   expires_at=row.expires_at, privacy=dict(row.privacy or {}))


def get(ws: str, ds_id: str) -> Dataset | None:
    if not ds_id.isalnum():
        return None
    with session() as s:
        row = s.scalar(sa.select(DatasetRow).where(DatasetRow.id == ds_id, DatasetRow.workspace_id == ws))
        return _load(s, row) if row else None


def list_all(ws: str) -> list[Dataset]:
    with session() as s:
        rows = s.scalars(sa.select(DatasetRow).where(DatasetRow.workspace_id == ws)
                         .order_by(DatasetRow.updated_at.desc(), DatasetRow.created_at.desc())).all()
        return [_load(s, r) for r in rows]


def save(ds: Dataset) -> None:
    """Upsert the dataset row and sync its version rows with `history` (rows past the head of history are dropped)."""
    ensure_workspace(ds.workspace_id)
    with session() as s:
        row = s.get(DatasetRow, ds.id)
        if row is not None and row.workspace_id != ds.workspace_id:
            raise NotFound("dataset not found")
        if row is None:
            row = DatasetRow(id=ds.id, workspace_id=ds.workspace_id, created_at=_now())
            if settings.dataset_ttl_days > 0 and ds.expires_at is None:
                ds.expires_at = (datetime.now(UTC) + timedelta(days=settings.dataset_ttl_days)).isoformat(timespec="seconds")
            s.add(row)
        row.name, row.table_name, row.version = ds.name, ds.table, ds.version
        apply_privacy(ds.semantic, ds.profile, ds.privacy)  # keep each dimension's `private` flag current
        row.semantic = ds.semantic.model_dump(mode="json")
        row.privacy, row.expires_at = dict(ds.privacy), ds.expires_at
        row.updated_at = _now()
        s.flush()
        have = {v.version: v for v in s.scalars(sa.select(DatasetVersionRow)
                                                .where(DatasetVersionRow.dataset_id == ds.id))}
        for e in ds.history:
            v = have.get(e.version)
            if v is None:
                v = DatasetVersionRow(dataset_id=ds.id, version=e.version, parquet_key=dataset_key(ds.id, e.version))
                s.add(v)
            v.entry = e.model_dump(mode="json")
            if e.version == ds.version:
                v.profile = ds.profile.model_dump(mode="json")
        for ver, v in have.items():
            if ver >= len(ds.history):
                s.delete(v)


_SAVE_LOCK = threading.RLock()  # in-process; the advisory lock below covers other processes on Postgres


@contextmanager
def _locked(ds_id: str):
    with _SAVE_LOCK, advisory_lock(f"dataset:{ds_id}"):
        yield


# ------------------------------ create ------------------------------
def create_from_upload(ws: str, raw: bytes, filename: str) -> Dataset:
    ds_id = uuid.uuid4().hex[:12]
    out = parquet_path(ds_id)
    try:
        ingest_bytes(raw, filename, out)
        return _finish(ws, ds_id, filename, out)
    except Exception:
        shutil.rmtree(out.parent, ignore_errors=True)
        raise


def create_from_parquet(ws: str, src: Path, name: str) -> Dataset:
    ds_id = uuid.uuid4().hex[:12]
    out = parquet_path(ds_id)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copy(src, out)
        return _finish(ws, ds_id, name, out)
    except Exception:
        shutil.rmtree(out.parent, ignore_errors=True)
        raise


def _finish(ws: str, ds_id: str, filename: str, out: Path) -> Dataset:
    prof = profile_parquet(out)
    tbl = table_name(filename)
    schema = read_schema(out)
    ds = Dataset(id=ds_id, name=filename, table=tbl, profile=prof,
                 semantic=infer_semantic_layer(tbl, prof), workspace_id=ws,
                 history=[HistoryEntry(version=0, kind="upload", description=f"Uploaded {filename}",
                                       row_count=prof.row_count, created_at=_now(), raw_schema=schema,
                                       raw_rows=prof.row_count, filename=filename)])
    save(ds)
    return ds


def set_privacy(ws: str, ds_id: str, column: str, share_examples: bool) -> Dataset:
    """Owner's choice for one column: may example values be sent to the AI? (Flagged columns default to no.)"""
    with _locked(ds_id):
        ds = _need(ws, ds_id)
        if column not in {c.name for c in ds.profile.columns}:
            raise StoreError(f"no such column: {column}")
        ds.privacy[column] = share_examples
        save(ds)
        return ds


def remember_choice(ws: str, ds_id: str, question: str, ir, mark_hint: str | None, term: str | None) -> Dataset | None:
    """Re-read, record the user's refraction choice in the semantic layer, and persist."""
    with _locked(ds_id):
        ds = get(ws, ds_id)
        if ds is None:
            return None
        ds.semantic.remember(question, ir, mark_hint, term)
        save(ds)
    return ds


# ------------------------------ versions, undo, recipes (P3) ------------------------------
def _need(ws: str, ds_id: str) -> Dataset:
    ds = get(ws, ds_id)
    if ds is None:
        raise NotFound("dataset not found")
    return ds


def _profile_for(ds_id: str, v: int) -> DatasetProfile:
    with session() as s:
        cached = s.scalar(sa.select(DatasetVersionRow.profile).where(DatasetVersionRow.dataset_id == ds_id,
                                                                      DatasetVersionRow.version == v))
    if cached:
        return DatasetProfile.model_validate(cached)
    return profile_parquet(parquet_path(ds_id, v))


def reinfer(old: SemanticLayer, table: str, profile: DatasetProfile) -> SemanticLayer:
    """Rebuild the semantic layer for a new data version, keeping what the user taught it:
    confirmation, learned synonyms, and remembered refraction choices that still compile."""
    new = infer_semantic_layer(table, profile)
    new.confirmed = old.confirmed
    old_m = {m.name: m for m in old.metrics}
    for m in new.metrics:
        if m.name in old_m:
            m.synonyms = list(old_m[m.name].synonyms)
    new.resolved = [r for r in old.resolved if _compiles(r.ir, new)]
    return new


def _compiles(ir, layer: SemanticLayer) -> bool:
    try:
        compile_ir(ir, layer)
    except Exception:  # the choice referred to something this version no longer has
        return False
    return True


def _checkout(ds: Dataset, version: int) -> None:
    ds.profile = _profile_for(ds.id, version)
    ds.semantic = reinfer(ds.semantic, ds.table, ds.profile)
    ds.version = version


def _drop_redo(ds: Dataset) -> None:
    for e in ds.history[ds.version + 1:]:
        storage.delete(dataset_key(ds.id, e.version))
    ds.history = ds.history[: ds.version + 1]


def _stage(ds_id: str) -> Path:
    st = _dir(ds_id) / ".stage"
    shutil.rmtree(st, ignore_errors=True)
    st.mkdir(parents=True)
    return st


def apply_ops(ws: str, ds_id: str, ops: list[dict], base_version: int) -> Dataset:
    """Apply approved ops in order; each becomes a version. All-or-nothing; stale `base_version` is refused."""
    with _locked(ds_id):
        ds = _need(ws, ds_id)
        if ds.version != base_version:
            raise VersionConflict(f"dataset is at v{ds.version}, not v{base_version}: reload and review again")
        if not ops:
            raise StoreError("no operations to apply")
        try:
            parsed = [parse_op(o) for o in ops]
        except ValueError as e:
            raise OpError(f"invalid operation: {str(e).splitlines()[0]}") from e
        stage = _stage(ds_id)
        try:
            cur, entries = parquet_path(ds_id, ds.version), []
            for i, op in enumerate(parsed):
                v = ds.version + 1 + i
                dst = stage / f"v{v}.parquet"
                pv = run_op(cur, dst, op)
                entries.append(HistoryEntry(version=v, kind="op", description=pv.description, op=pv.op,
                                            affected_rows=pv.affected_rows, row_count=pv.rows_after,
                                            created_at=_now()))
                cur = dst
            _drop_redo(ds)
            for f in stage.glob("v*.parquet"):
                f.replace(_dir(ds_id) / f.name)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
        ds.history += entries
        _checkout(ds, entries[-1].version)
        save(ds)
        return ds


def undo(ws: str, ds_id: str) -> Dataset:
    with _locked(ds_id):
        ds = _need(ws, ds_id)
        if ds.version == 0:
            raise StoreError("nothing to undo")
        _checkout(ds, ds.version - 1)
        save(ds)
        return ds


def redo(ws: str, ds_id: str) -> Dataset:
    with _locked(ds_id):
        ds = _need(ws, ds_id)
        if ds.version + 1 >= len(ds.history):
            raise StoreError("nothing to redo")
        _checkout(ds, ds.version + 1)
        save(ds)
        return ds


class Recipe(BaseModel):
    dataset: str
    version: int
    ops: list[dict]  # replayed, in order, on a new upload of the same shape
    contract: list[tuple[str, str]]  # raw column names and types the recipe expects
    contract_rows: int
    log: list[HistoryEntry]  # the full transform log up to the current version


def recipe(ds: Dataset) -> Recipe:
    live = ds.history[: ds.version + 1]
    ops = [e.op for e in live if e.kind == "op" and e.op]
    raw = next(e for e in reversed(live) if e.kind in ("upload", "refresh"))
    schema = raw.raw_schema or read_schema(parquet_path(ds.id, 0))
    return Recipe(dataset=ds.name, version=ds.version, ops=ops, contract=schema,
                  contract_rows=raw.raw_rows or live[0].row_count, log=live)


def _kind(dtype: str) -> str:
    d = dtype.upper()
    if d.startswith(("DATE", "TIMESTAMP")):
        return "date"
    if d.startswith("VARCHAR"):
        return "text"
    if d.startswith("BOOL"):
        return "boolean"
    return "number"


def check_contract(contract: list[tuple[str, str]], old_rows: int, new: list[tuple[str, str]],
                   new_rows: int) -> list[ContractCheck]:
    out: list[ContractCheck] = []
    have, want = dict(new), dict(contract)
    for n, want_t in want.items():
        if n not in have:
            out.append(ContractCheck(name=f"column {n}", status="fail", detail=f"'{n}' is missing from the new file"))
        elif _kind(have[n]) != _kind(want_t):
            out.append(ContractCheck(name=f"column {n}", status="warn",
                                     detail=f"'{n}' changed from {_kind(want_t)} to {_kind(have[n])}"))
    for n in have:
        if n not in want:
            out.append(ContractCheck(name=f"column {n}", status="warn",
                                     detail=f"new column '{n}' is not covered by the cleaning recipe"))
    if old_rows and abs(new_rows - old_rows) / old_rows > 0.5:
        out.append(ContractCheck(name="row count", status="warn",
                                 detail=f"rows changed from {old_rows:,} to {new_rows:,} (more than 50%)"))
    if not out:
        out.append(ContractCheck(name="schema", status="pass",
                                 detail=f"all {len(want)} columns present with the same types; {new_rows:,} rows"))
    return out


def refresh(ws: str, ds_id: str, raw: bytes, filename: str) -> tuple[Dataset | None, RefreshReport]:
    """Replay the dataset's recipe on a new export of the same report. Refuses (changing nothing) if the
    data contract is broken or any op can't run; otherwise adds one version with a report of what changed."""
    with _locked(ds_id):
        ds = _need(ws, ds_id)
        rec = recipe(ds)
        stage = _stage(ds_id)
        try:
            cur = stage / "raw.parquet"
            n = ingest_bytes(raw, filename, cur)  # IngestError propagates as a 400
            checks = check_contract(rec.contract, rec.contract_rows, read_schema(cur), n)
            before = ds.history[ds.version].row_count
            report = RefreshReport(ok=True, filename=filename, checks=checks, rows_before=before, rows_after=n)
            if any(c.status == "fail" for c in checks):
                report.ok = False
                return None, report
            try:
                for i, o in enumerate(rec.ops):
                    pv = run_op(cur, stage / f"c{i}.parquet", parse_op(o))
                    report.ops.append(OpReport(description=pv.description, affected_rows=pv.affected_rows))
                    cur = stage / f"c{i}.parquet"
            except (OpError, ValueError) as e:
                report.ok = False
                report.checks.append(ContractCheck(name="replay", status="fail", detail=str(e)))
                return None, report
            report.rows_after = read_rows(cur)
            raw_schema = read_schema(stage / "raw.parquet")
            _drop_redo(ds)
            v = ds.version + 1
            shutil.copy(cur, parquet_path(ds_id, v))
            ds.history.append(HistoryEntry(
                version=v, kind="refresh", description=f"Refreshed from {filename}", affected_rows=n,
                row_count=report.rows_after, created_at=_now(), raw_schema=raw_schema, raw_rows=n,
                filename=filename, report=report))
            _checkout(ds, v)
            save(ds)
            return ds, report
        finally:
            shutil.rmtree(stage, ignore_errors=True)


def read_rows(path: Path) -> int:
    con = locked_connection([path])
    try:
        return int(con.execute(f"SELECT COUNT(*) FROM read_parquet({quote_literal(str(path))})").fetchone()[0])
    finally:
        con.close()


__all__ = [
    "ContractCheck",
    "Dataset",
    "HistoryEntry",
    "NotFound",
    "Recipe",
    "RefreshReport",
    "StoreError",
    "VersionConflict",
    "apply_ops",
    "create_from_parquet",
    "create_from_upload",
    "get",
    "list_all",
    "parquet_path",
    "recipe",
    "redo",
    "refresh",
    "remember_choice",
    "save",
    "undo",
]
