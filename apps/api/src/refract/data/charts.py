"""Deterministic chart selection and titles. The LLM may hint a mark; rules validate it."""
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


def _title(ir: QueryIR, layer: SemanticLayer) -> str:
    ms = [layer.metric(m).label if layer.metric(m) else m for m in ir.metrics]
    ds = [layer.dimension(d).label if layer.dimension(d) else d for d in ir.dimensions]
    t = " and ".join(ms)
    if ds:
        t += " by " + ", ".join(ds)
    if ir.time_grain and any((layer.dimension(d) and layer.dimension(d).kind == "temporal") for d in ir.dimensions):
        t = t.replace(" by ", f" by {ir.time_grain}: ", 1) if False else t
    return t[:120]
