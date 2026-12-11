"""Object storage seam. Parquet lives on local disk for now (R2 arrives in P7); only the key is stored in Postgres.
DuckDB always reads a local path, which keeps the sandbox `allowed_paths` invariant."""
from pathlib import Path
from typing import Protocol

from ..config import settings


class Storage(Protocol):
    def path_for(self, key: str) -> Path: ...
    def delete(self, key: str) -> None: ...
    def exists(self, key: str) -> bool: ...


class LocalStorage:
    def __init__(self, root: Path | None = None) -> None:
        self._root = root

    @property
    def root(self) -> Path:
        r = self._root or Path(settings.data_dir)
        r.mkdir(parents=True, exist_ok=True)
        return r

    def path_for(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root.resolve() not in p.parents:
            raise ValueError("storage key escapes the data directory")
        return p

    def delete(self, key: str) -> None:
        self.path_for(key).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self.path_for(key).exists()


storage: Storage = LocalStorage()


def dataset_key(ds_id: str, version: int) -> str:
    return f"datasets/{ds_id}/v{version}.parquet"
