"""File-backed dataset store (P1). Postgres metadata + object storage arrive with auth."""
import json
import uuid
from pathlib import Path

from pydantic import BaseModel

from ..config import settings
from .ingest import ingest_bytes, table_name
from .profile import DatasetProfile, profile_parquet
from .semantic import SemanticLayer, infer_semantic_layer


class Dataset(BaseModel):
    id: str
    name: str
    table: str
    version: int = 0
    profile: DatasetProfile
    semantic: SemanticLayer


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
    ds = Dataset(id=ds_id, name=filename, table=tbl, profile=prof,
                 semantic=infer_semantic_layer(tbl, prof))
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


def save(ds: Dataset) -> None:
    (parquet_path(ds.id).parent / "meta.json").write_text(ds.model_dump_json(indent=2))


__all__ = [
    "Dataset",
    "create_from_parquet",
    "create_from_upload",
    "get",
    "json",
    "list_all",
    "parquet_path",
    "save",
]
