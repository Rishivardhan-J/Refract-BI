"""Deterministic chart selection and titles. The LLM may hint a mark; rules validate it."""
import re

from ..spec import ChartSpec, QueryIR
from .semantic import SemanticLayer


def choose_chart(ir: QueryIR, layer: SemanticLayer, n_rows: int, hint: str | None = None) -> ChartSpec:
    dims = [layer.dimension(d) for d in ir.dimensions]
    temporal = next((d for d in dims if d and d.kind == "temporal"), None)
    cats = [d for d in dims if d and d.kind != "temporal"]
    m0 = ir.metrics[0]
    title = _title(ir, layer)

    if not dims and len(ir.metrics) == 1 and n_rows == 1:
        return ChartSpec(mark="kpi", y=m0, title=title)
    if not dims:
        return ChartSpec(mark="table", title=title)
    if temporal and len(dims) <= 2:
        mark = hint if hint in ("line", "area", "bar") else "line"
        return ChartSpec(mark=mark, x=temporal.name, y=m0,
                         color=cats[0].name if cats else None, title=title)
    if len(dims) == 1 and cats:
        mark = hint if hint in ("bar", "table") else "bar"
        return ChartSpec(mark=mark, x=cats[0].name, y=m0, title=title)
    if len(cats) == 2:
        return ChartSpec(mark="bar", x=cats[0].name, y=m0, color=cats[1].name, title=title)
    return ChartSpec(mark="table", title=title)


def choose_generic_chart(columns: list[str], rows: list[list], title: str = "Custom query") -> ChartSpec:
    """Chart for results with no IR (custom SQL): a KPI for one numeric cell, otherwise a table."""
    ident = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
    if len(columns) == 1 and len(rows) == 1 and ident.match(columns[0]) \
            and isinstance(rows[0][0], (int, float)) and not isinstance(rows[0][0], bool):
        return ChartSpec(mark="kpi", y=columns[0], title=title)
    return ChartSpec(mark="table", title=title)


def _title(ir: QueryIR, layer: SemanticLayer) -> str:
    ms = [layer.metric(m).label if layer.metric(m) else m for m in ir.metrics]
    ds = []
    for d in ir.dimensions:
        dim = layer.dimension(d)
        label = dim.label if dim else d
        ds.append(f"{label} ({ir.time_grain})" if ir.time_grain and dim and dim.kind == "temporal" else label)
    t = " and ".join(ms)
    if ds:
        t += " by " + ", ".join(ds)
    # a filtered answer must not read like the grand total: name the values it is limited to
    where = []
    for f in ir.filters:
        if f.op == "eq" and f.value is not None:
            where.append(str(f.value))
        elif f.op == "in" and isinstance(f.value, list) and f.value:
            where.append("/".join(str(v) for v in f.value[:3]))
    if where:
        t += f" ({', '.join(where[:3])})"
    return t[:120]
