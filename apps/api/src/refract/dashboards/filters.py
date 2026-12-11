"""Global filters and cross-filters, applied as IR merges: a filter value becomes an `IRFilter` appended to the
tile's own filters. Nothing is ever interpolated into SQL here; the compiler quotes and escapes."""
from typing import Any

from pydantic import BaseModel, Field

from ..data.semantic import SemanticLayer
from ..spec import DashboardSpec, FilterSpec, IRFilter, QueryIR

MAX_VALUES = 200
Scalar = str | int | float | bool


class FilterError(ValueError):
    pass


class CrossFilter(BaseModel):
    """A mark the user clicked: keep only rows where `field` is one of `values`."""

    source_tile: str
    field: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
    values: list[Scalar] = Field(min_length=1, max_length=MAX_VALUES)


def _scalar(v: Any, what: str) -> Scalar:
    if isinstance(v, (str, int, float, bool)):
        return v
    raise FilterError(f"{what}: expected a single value")


def effective_values(spec: DashboardSpec, values: dict[str, Any]) -> dict[str, Any]:
    """Client-sent values win; a filter the client didn't mention uses its saved default; null clears it."""
    out: dict[str, Any] = {}
    for f in spec.filters:
        out[f.id] = values.get(f.id, f.default)
    return out


def filter_for(f: FilterSpec, value: Any, layer: SemanticLayer) -> tuple[IRFilter | list[IRFilter] | None, str | None]:
    """The IR filter(s) for one control value, or (None, note) when it cannot apply."""
    if value is None or value == [] or value == "":
        return None, None
    dim = layer.dimension(f.field)
    if dim is None:
        return None, f"filter '{f.label or f.field}' does not apply: this tile has no '{f.field}'"
    if f.type == "select":
        return IRFilter(field=f.field, op="eq", value=_scalar(value, f.label or f.field)), None
    if f.type == "multiselect":
        if not isinstance(value, list):
            value = [value]
        if len(value) > MAX_VALUES:
            raise FilterError(f"{f.label or f.field}: too many values")
        return IRFilter(field=f.field, op="in", value=[_scalar(x, f.field) for x in value]), None
    if f.type == "daterange":
        if not (isinstance(value, list) and len(value) == 2):
            raise FilterError(f"{f.label or f.field}: expected [from, to]")
        lo, hi = value
        out = []
        if lo not in (None, ""):
            out.append(IRFilter(field=f.field, op="gte", value=str(lo)))
        if hi not in (None, ""):
            hi = str(hi)
            if len(hi) == 10:  # a bare date means "through the end of that day" (matters for timestamp columns)
                hi += " 23:59:59.999999"
            out.append(IRFilter(field=f.field, op="lte", value=hi))
        return (out or None), None
    raise FilterError(f"unsupported filter type: {f.type}")


def merge_filters(ir: QueryIR, spec: DashboardSpec, values: dict[str, Any], layer: SemanticLayer,
                  cross: list[CrossFilter] | None = None, tile_id: str | None = None
                  ) -> tuple[QueryIR, list[str]]:
    """IR with the dashboard's active filters (and cross-filters from *other* tiles) added. Both the tile's own
    filters and the global ones apply (AND). Returns (merged IR, notes for filters that were skipped)."""
    extra: list[IRFilter] = []
    notes: list[str] = []
    eff = effective_values(spec, values)
    for f in spec.filters:
        got, note = filter_for(f, eff.get(f.id), layer)
        if note:
            notes.append(note)
        if isinstance(got, list):
            extra += got
        elif got is not None:
            extra.append(got)
    for cf in cross or []:
        if cf.source_tile == tile_id:
            continue  # clicking a bar must not filter the chart it was clicked on
        if layer.dimension(cf.field) is None:
            notes.append(f"cross-filter on '{cf.field}' does not apply to this tile")
            continue
        extra.append(IRFilter(field=cf.field, op="in", value=list(cf.values)))  # type: ignore[arg-type]
    if not extra:
        return ir, notes
    if len(ir.filters) + len(extra) > 20:
        raise FilterError("too many filters on one tile")
    return ir.model_copy(update={"filters": [*ir.filters, *extra]}), notes
