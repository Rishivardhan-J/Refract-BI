"""One-off: import datasets from the pre-Postgres file layout (`<data_dir>/datasets/*/meta.json`) into the database.

    uv run python -m refract.db.import_legacy [workspace_id]

Defaults to the local dev workspace. Safe to re-run: datasets already imported are skipped."""
import sys
from pathlib import Path

import sqlalchemy as sa

from ..config import settings
from ..data import store
from ..data.profile import DatasetProfile
from ..db import session
from ..db.models import DatasetRow


def import_all(ws: str, root: Path | None = None) -> int:
    root = root or Path(settings.data_dir) / "datasets"
    n = 0
    for meta in sorted(root.glob("*/meta.json")):
        ds = store.Dataset.model_validate_json(meta.read_text())
        with session() as s:
            if s.scalar(sa.select(DatasetRow.id).where(DatasetRow.id == ds.id)):
                continue
        ds.workspace_id = ws
        pf = meta.parent / f"profile_v{ds.version}.json"
        if pf.exists():
            ds.profile = DatasetProfile.model_validate_json(pf.read_text())
        store.save(ds)
        n += 1
    return n


if __name__ == "__main__":
    from ..api.auth import DEV_WORKSPACE
    from ..db import migrate

    migrate.upgrade()
    print(f"imported {import_all(sys.argv[1] if len(sys.argv) > 1 else DEV_WORKSPACE)} dataset(s)")
