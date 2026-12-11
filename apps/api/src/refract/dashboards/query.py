"""Evaluate a dashboard's tiles against one dataset version: IR -> SQL -> sandboxed DuckDB -> deterministic
verification. No LLM calls (cost, latency); the answer-time judge already ran when the tile was pinned."""
import hashlib
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ..agent.verify import verify
from ..data.charts import choose_chart
from ..data.compiler import CompileError, compile_ir
from ..data.profile import DatasetProfile
from ..data.semantic import SemanticLayer
from ..sandbox.executor import run_query
from ..spec import DashboardSpec, QueryIR, TileSpec
from .filters import CrossFilter, FilterError, effective_values, filter_for, merge_filters

_CACHE: OrderedDict[tuple, dict] = OrderedDict()
_CACHE_LOCK = threading.Lock()
CACHE_MAX = 256
POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="tile")


def _fingerprint(path: Path) -> tuple[int, int]:
    """Identity of the data file. Version numbers are reused after undo + a new edit; the file itself is the truth."""
    st = path.stat()
    return (st.st_mtime_ns, st.st_size)


def run_ir(ir: QueryIR, layer: SemanticLayer, profile: DatasetProfile, path: Path, question: str,
           dataset_id: str) -> dict[str, Any]:
    """Compile, execute and verify one IR; cached by (dataset, file fingerprint, sql hash)."""
    c = compile_ir(ir, layer)
    key = (dataset_id, _fingerprint(path), hashlib.sha256(c.sql.encode()).hexdigest())
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
            return hit
    r = run_query(c.sql, {layer.table: path})
    columns, rows = r.columns, [list(x) for x in r.rows]
    try:
        v = verify(question=question, ir=ir, layer=layer, profile=profile, path=path, columns=columns, rows=rows,
                   truncated=r.truncated, explanation=c.explanation, judge=None)
        verification = {"status": v.status, "reason": v.reason}
    except Exception:
        verification = {"status": "unverified", "reason": "Verification could not run."}
    out = {"columns": columns, "rows": rows, "truncated": r.truncated, "sql": c.sql, "verification": verification,
           "explanation": c.explanation}
    with _CACHE_LOCK:
        _CACHE[key] = out
        while len(_CACHE) > CACHE_MAX:
            _CACHE.popitem(last=False)
    return out


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def _chart_for(tile: TileSpec, res: dict, layer: SemanticLayer) -> dict:
    ch = tile.chart
    cols = set(res["columns"])
    ok = all(a is None or a in cols for a in (ch.x, ch.y, ch.color))
    if not ok:  # e.g. the metric was renamed: fall back to the rule-chosen chart rather than drawing nothing
        ch = choose_chart(tile.query, layer, len(res["rows"]), None).model_copy(update={"title": ch.title})
    return ch.model_dump(exclude_none=True)


def run_tile(tile: TileSpec, spec: DashboardSpec, values: dict[str, Any], cross: list[CrossFilter],
             layer: SemanticLayer, profile: DatasetProfile, path: Path, dataset_id: str) -> dict[str, Any]:
    base = {"id": tile.id, "layout": tile.layout.model_dump(), "question": tile.question}
    try:
        ir, notes = merge_filters(tile.query, spec, values, layer, cross, tile.id)
        res = run_ir(ir, layer, profile, path, tile.question or tile.chart.title or "dashboard tile", dataset_id)
    except (CompileError, FilterError) as e:
        return {**base, "chart": tile.chart.model_dump(exclude_none=True), "error": str(e)}
    except Exception as e:  # one broken tile must never take the dashboard down
        return {**base, "chart": tile.chart.model_dump(exclude_none=True),
                "error": f"This tile could not run ({type(e).__name__})."}
    return {**base, "chart": _chart_for(tile, res, layer), "columns": res["columns"], "rows": res["rows"],
            "truncated": res["truncated"], "sql": res["sql"], "verification": res["verification"],
            "notes": notes, "explanation": res["explanation"], "error": None}


def run_dashboard(spec: DashboardSpec, values: dict[str, Any], cross: list[CrossFilter], layer: SemanticLayer,
                  profile: DatasetProfile, path: Path, dataset_id: str) -> list[dict[str, Any]]:
    eff = effective_values(spec, values)
    for f in spec.filters:  # a malformed value is the caller's mistake: fail the request, not every tile
        filter_for(f, eff.get(f.id), layer)
    futs = [POOL.submit(run_tile, t, spec, values, cross, layer, profile, path, dataset_id) for t in spec.tiles]
    return [f.result() for f in futs]


def field_values(layer: SemanticLayer, path: Path, field: str) -> dict[str, Any]:
    """Distinct values (categorical) or min/max (date) for a filter control, via the same sandboxed path."""
    dim = layer.dimension(field)
    if dim is None:
        raise CompileError(f"unknown dimension: {field}")
    q = '"' + field.replace('"', '""') + '"'
    t = '"' + layer.table.replace('"', '""') + '"'
    if dim.kind == "temporal":
        r = run_query(f"SELECT CAST(MIN({q}) AS VARCHAR), CAST(MAX({q}) AS VARCHAR) FROM {t}", {layer.table: path})
        lo, hi = r.rows[0] if r.rows else (None, None)
        return {"kind": "temporal", "min": (lo or "")[:10] or None, "max": (hi or "")[:10] or None}
    r = run_query(f"SELECT DISTINCT CAST({q} AS VARCHAR) AS v FROM {t} WHERE {q} IS NOT NULL ORDER BY 1 LIMIT 201",
                  {layer.table: path})
    vals = [x[0] for x in r.rows]
    return {"kind": dim.kind, "values": vals[:200], "truncated": len(vals) > 200}
