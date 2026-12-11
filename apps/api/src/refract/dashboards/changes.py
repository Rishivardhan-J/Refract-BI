"""'What changed' after the data behind a dashboard moved (a refresh, cleaning, undo). Reuses the dataset history and
refresh report, and compares each tile on the version the user last saw against the current one."""
import logging
from typing import Any

from pydantic import BaseModel

from ..data import store as datasets
from . import query
from . import store as dashboards

log = logging.getLogger(__name__)


class TileDiff(BaseModel):
    tile_id: str
    title: str
    kind: str  # "value" (single number) | "total" (sum of the first metric) | "rows"
    before: float | None
    after: float | None
    rows_before: int
    rows_after: int


class Changes(BaseModel):
    changed: bool
    from_version: int
    to_version: int
    entries: list[dict[str, Any]]
    tiles: list[TileDiff]
    reverted: bool = False


def _summary(res: dict, metric: str, kpi: bool) -> tuple[float | None, int]:
    rows, cols = res["rows"], res["columns"]
    if metric not in cols:
        return None, len(rows)
    i = cols.index(metric)
    vals = [r[i] for r in rows if isinstance(r[i], (int, float)) and not isinstance(r[i], bool)]
    if not vals:
        return None, len(rows)
    return (float(vals[0]) if kpi else float(sum(vals))), len(rows)


def compute(ws: str, dash_id: str) -> Changes:
    dash = dashboards.get(ws, dash_id)
    ds = datasets.get(ws, dash.dataset_id)
    if ds is None:
        raise datasets.NotFound("dataset not found")
    seen, head = dash.seen_dataset_version, ds.version
    if seen == head:
        return Changes(changed=False, from_version=seen, to_version=head, entries=[], tiles=[])
    lo, hi = (seen, head) if seen < head else (head, seen)
    entries = [e.model_dump(mode="json", include={"version", "kind", "description", "affected_rows", "row_count",
                                                  "created_at", "report"})
               for e in ds.history if lo < e.version <= hi]
    tiles: list[TileDiff] = []
    old_path = datasets.parquet_path(ds.id, seen)
    if old_path.exists():
        new_path = datasets.parquet_path(ds.id, head)
        for t in dash.spec.tiles:
            try:
                a = query.run_ir(t.query, ds.semantic, ds.profile, old_path, "diff", ds.id)
                b = query.run_ir(t.query, ds.semantic, ds.profile, new_path, "diff", ds.id)
            except Exception:  # the tile can't run on one side (e.g. a column was dropped): nothing to compare
                log.debug("tile %s skipped in change diff", t.id, exc_info=True)
                continue
            m = t.query.metrics[0]
            kpi = t.chart.mark == "kpi"
            va, ra = _summary(a, m, kpi)
            vb, rb = _summary(b, m, kpi)
            if va == vb and ra == rb:
                continue
            tiles.append(TileDiff(tile_id=t.id, title=t.chart.title or m, kind="value" if kpi else "total",
                                  before=va, after=vb, rows_before=ra, rows_after=rb))
    return Changes(changed=True, from_version=seen, to_version=head, entries=entries, tiles=tiles,
                   reverted=head < seen)
