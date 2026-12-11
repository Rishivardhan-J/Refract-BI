"""File-backed dataset store (P1). Postgres metadata + object storage arrive with auth."""
import json
import shutil
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, model_validator

from ..config import settings
from .clean.ops import OpError, parse_op, read_schema, run_op
from .compiler import compile_ir
from .ingest import ingest_bytes, table_name
from .profile import DatasetProfile, profile_parquet
from .semantic import SemanticLayer, infer_semantic_layer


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


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Dataset(BaseModel):
    id: str
    name: str
    table: str
    version: int = 0  # head: which entry of `history` is live
    profile: DatasetProfile
    semantic: SemanticLayer
    history: list[HistoryEntry] = []

    @model_validator(mode="after")
    def _ensure_history(self) -> "Dataset":
        if not self.history:  # datasets saved before P3
            self.history = [HistoryEntry(version=0, kind="upload", description="Original upload",
                                         row_count=self.profile.row_count, created_at=_now())]
        return self


def _root() -> Path:
    p = Path(settings.data_dir) / "datasets"
    p.mkdir(parents=True, exist_ok=True)
    return p


def parquet_path(ds_id: str, version: int = 0) -> Path:
    return _root() / ds_id / f"v{version}.parquet"


def create_from_upload(raw: bytes, filename: str) -> Dataset:
    ds_id = uuid.uuid4().hex[:12]
    out = parquet_path(ds_id)
    try:
        ingest_bytes(raw, filename, out)
        return _finish(ds_id, filename, out)
    except Exception:
        for f in out.parent.glob("*"):
            f.unlink(missing_ok=True)
        out.parent.rmdir() if out.parent.exists() else None
        raise


def create_from_parquet(src: Path, name: str) -> Dataset:
    import shutil

    ds_id = uuid.uuid4().hex[:12]
    out = parquet_path(ds_id)
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, out)
    return _finish(ds_id, name, out)


def _finish(ds_id: str, filename: str, out: Path) -> Dataset:
    prof = profile_parquet(out)
    tbl = table_name(filename)
    schema = read_schema(out)
    ds = Dataset(id=ds_id, name=filename, table=tbl, profile=prof,
                 semantic=infer_semantic_layer(tbl, prof),
                 history=[HistoryEntry(version=0, kind="upload", description=f"Uploaded {filename}",
                                       row_count=prof.row_count, created_at=_now(), raw_schema=schema,
                                       raw_rows=prof.row_count, filename=filename)])
    (out.parent / "meta.json").write_text(ds.model_dump_json(indent=2))
    return ds


def get(ds_id: str) -> Dataset | None:
    if not ds_id.isalnum():
        return None
    f = _root() / ds_id / "meta.json"
    return Dataset.model_validate_json(f.read_text()) if f.exists() else None


def list_all() -> list[Dataset]:
    out = []
    for f in sorted(_root().glob("*/meta.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        out.append(Dataset.model_validate_json(f.read_text()))
    return out


_SAVE_LOCK = threading.RLock()  # guards every read-modify-write of a dataset (single process)


def save(ds: Dataset) -> None:
    f = parquet_path(ds.id).parent / "meta.json"
    with _SAVE_LOCK:  # write-then-rename so a concurrent reader never sees a half-written file
        tmp = f.with_suffix(".tmp")
        tmp.write_text(ds.model_dump_json(indent=2))
        tmp.replace(f)


def remember_choice(ds_id: str, question: str, ir, mark_hint: str | None, term: str | None) -> Dataset | None:
    """Re-read, record the user's refraction choice in the semantic layer, and persist (atomic per process)."""
    with _SAVE_LOCK:
        ds = get(ds_id)
        if ds is None:
            return None
        ds.semantic.remember(question, ir, mark_hint, term)
        save(ds)
    return ds


# ------------------------------ versions, undo, recipes (P3) ------------------------------
def _dir(ds_id: str) -> Path:
    return parquet_path(ds_id).parent


def _need(ds_id: str) -> Dataset:
    ds = get(ds_id)
    if ds is None:
        raise NotFound("dataset not found")
    return ds


def _profile_file(ds_id: str, v: int) -> Path:
    return _dir(ds_id) / f"profile_v{v}.json"


def _profile_for(ds_id: str, v: int) -> DatasetProfile:
    f = _profile_file(ds_id, v)
    try:
        return DatasetProfile.model_validate_json(f.read_text())
    except (OSError, ValueError):
        prof = profile_parquet(parquet_path(ds_id, v))
        f.write_text(prof.model_dump_json())
        return prof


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
        parquet_path(ds.id, e.version).unlink(missing_ok=True)
        _profile_file(ds.id, e.version).unlink(missing_ok=True)
    ds.history = ds.history[: ds.version + 1]


def _stage(ds_id: str) -> Path:
    st = _dir(ds_id) / ".stage"
    shutil.rmtree(st, ignore_errors=True)
    st.mkdir(parents=True)
    return st


def apply_ops(ds_id: str, ops: list[dict], base_version: int) -> Dataset:
    """Apply approved ops in order; each becomes a version. All-or-nothing; stale `base_version` is refused."""
    with _SAVE_LOCK:
        ds = _need(ds_id)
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


def undo(ds_id: str) -> Dataset:
    with _SAVE_LOCK:
        ds = _need(ds_id)
        if ds.version == 0:
            raise StoreError("nothing to undo")
        _checkout(ds, ds.version - 1)
        save(ds)
        return ds


def redo(ds_id: str) -> Dataset:
    with _SAVE_LOCK:
        ds = _need(ds_id)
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


def refresh(ds_id: str, raw: bytes, filename: str) -> tuple[Dataset | None, RefreshReport]:
    """Replay the dataset's recipe on a new export of the same report. Refuses (changing nothing) if the
    data contract is broken or any op can't run; otherwise adds one version with a report of what changed."""
    with _SAVE_LOCK:
        ds = _need(ds_id)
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
    import duckdb

    con = duckdb.connect(":memory:")
    try:
        return int(con.execute(f"SELECT COUNT(*) FROM read_parquet('{str(path).replace(chr(39), chr(39) * 2)}')").fetchone()[0])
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
    "json",
    "list_all",
    "parquet_path",
    "recipe",
    "redo",
    "refresh",
    "remember_choice",
    "save",
    "undo",
]
