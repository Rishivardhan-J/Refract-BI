"""Spec patches: the only way a dashboard changes. Chat edits, the click inspector, drag/resize and "pin" all
produce these typed ops; `apply_patches` is pure and refuses to produce a spec that would not compile.

Because a patch can only reference layer-defined metrics/dimensions, an edit can never smuggle SQL into a tile."""
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from ..data.charts import choose_chart
from ..data.compiler import CompileError, compile_ir
from ..data.semantic import SemanticLayer
from .dashboard import (
    ChartSpec,
    DashboardSpec,
    FilterSpec,
    FilterValue,
    Ident,
    Layout,
    QueryIR,
    TileSpec,
)

EDIT_MARKS = ("bar", "line", "area", "table", "kpi")
GRID_COLS = 12


class PatchError(ValueError):
    """The patch is well-formed but cannot be applied to this spec."""


class _Op(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AddTile(_Op):
    op: Literal["add_tile"] = "add_tile"
    tile: TileSpec
    auto_place: bool = True  # ignore tile.layout and put it in the first free slot


class RemoveTile(_Op):
    op: Literal["remove_tile"] = "remove_tile"
    id: Ident


class SetMark(_Op):
    op: Literal["set_mark"] = "set_mark"
    id: Ident
    mark: Literal["bar", "line", "area", "table", "kpi"]


class SetTitle(_Op):
    op: Literal["set_title"] = "set_title"
    id: Ident | None = None  # None = the dashboard itself
    title: str = Field(min_length=1, max_length=120)


class SetQuery(_Op):
    op: Literal["set_query"] = "set_query"
    id: Ident
    query: QueryIR


class TileLayout(_Op):
    id: Ident
    layout: Layout


class SetLayouts(_Op):
    op: Literal["set_layouts"] = "set_layouts"
    layouts: list[TileLayout] = Field(max_length=24)


class AddFilter(_Op):
    op: Literal["add_filter"] = "add_filter"
    filter: FilterSpec


class RemoveFilter(_Op):
    op: Literal["remove_filter"] = "remove_filter"
    id: Ident


class SetFilterDefault(_Op):
    op: Literal["set_filter_default"] = "set_filter_default"
    id: Ident
    value: FilterValue = None


SpecPatch = Annotated[
    AddTile | RemoveTile | SetMark | SetTitle | SetQuery | SetLayouts | AddFilter | RemoveFilter | SetFilterDefault,
    Field(discriminator="op"),
]
PatchList = TypeAdapter(list[SpecPatch])


def parse_patches(raw: list[dict]) -> list[SpecPatch]:
    try:
        return PatchList.validate_python(raw)
    except ValueError as e:
        raise PatchError(f"invalid patch: {str(e).splitlines()[0]}") from e


# ------------------------------ layout ------------------------------
def _overlaps(a: Layout, b: Layout) -> bool:
    return a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and b.y < a.y + a.h


def place(tiles: list[TileSpec], w: int = 6, h: int = 4) -> Layout:
    """First free slot, scanning rows top to bottom and columns left to right."""
    y = 0
    while True:
        for x in range(GRID_COLS - w + 1):
            cand = Layout(x=x, y=y, w=w, h=h)
            if not any(_overlaps(cand, t.layout) for t in tiles):
                return cand
        y += 1


def _unique_id(spec: DashboardSpec, want: str) -> str:
    used = {t.id for t in spec.tiles}
    if want not in used:
        return want
    base = re.sub(r"_\d+$", "", want)
    n = 2
    while f"{base}_{n}" in used:
        n += 1
    return f"{base}_{n}"


# ------------------------------ chart helpers ------------------------------
def rechart(tile_query: QueryIR, layer: SemanticLayer, mark: str, title: str | None) -> ChartSpec:
    """Axes for `mark` over this query, or PatchError saying why it can't be drawn that way."""
    dims = [layer.dimension(d) for d in tile_query.dimensions]
    temporal = next((d for d in dims if d and d.kind == "temporal"), None)
    cats = [d for d in dims if d and d.kind != "temporal"]
    m0 = tile_query.metrics[0]
    if mark == "table":
        return ChartSpec(mark="table", title=title)
    if mark == "kpi":
        if tile_query.dimensions or len(tile_query.metrics) != 1:
            raise PatchError("a number card needs one metric and no grouping")
        return ChartSpec(mark="kpi", y=m0, title=title)
    if mark in ("line", "area"):
        if temporal is None:
            raise PatchError(f"a {mark} chart needs a date to group by; this tile has none")
        return ChartSpec(mark=mark, x=temporal.name, y=m0, color=cats[0].name if cats else None, title=title)
    if mark == "bar":
        if not dims:
            raise PatchError("a bar chart needs something to group by")
        x = cats[0] if cats else temporal
        color = (cats[1] if len(cats) > 1 else (cats[0] if cats and temporal else None))
        return ChartSpec(mark="bar", x=x.name, y=m0, color=color.name if color and color.name != x.name else None,
                         title=title)
    raise PatchError(f"unsupported chart type: {mark}")


def _has_date(q: QueryIR, layer: SemanticLayer) -> bool:
    return any((d := layer.dimension(n)) is not None and d.kind == "temporal" for n in q.dimensions)


def _check_tile(tile: TileSpec, layer: SemanticLayer) -> None:
    try:
        compile_ir(tile.query, layer)
    except CompileError as e:
        raise PatchError(f"tile {tile.id}: {e}") from e


def _find(spec: DashboardSpec, tile_id: str) -> int:
    for i, t in enumerate(spec.tiles):
        if t.id == tile_id:
            return i
    raise PatchError(f"no tile {tile_id}")


# ------------------------------ apply ------------------------------
def apply_patches(spec: DashboardSpec, ops: list[SpecPatch], layer: SemanticLayer) -> DashboardSpec:
    """Return a new, validated spec. Only tiles/filters the patch touches are checked against `layer`, so a dashboard
    with a tile broken by a data refresh can still be edited (and the broken tile fixed or removed)."""
    new = spec.model_copy(deep=True)
    touched: set[str] = set()
    for op in ops:
        if isinstance(op, AddTile):
            tile = op.tile.model_copy(deep=True)
            tile.id = _unique_id(new, tile.id)
            if op.auto_place:
                tile.layout = place(new.tiles, tile.layout.w, tile.layout.h)
            new.tiles.append(tile)
            touched.add(tile.id)
        elif isinstance(op, RemoveTile):
            del new.tiles[_find(new, op.id)]
        elif isinstance(op, SetMark):
            t = new.tiles[_find(new, op.id)]
            t.chart = rechart(t.query, layer, op.mark, t.chart.title)
        elif isinstance(op, SetTitle):
            if op.id is None:
                new.title = op.title
            else:
                new.tiles[_find(new, op.id)].chart.title = op.title
        elif isinstance(op, SetQuery):
            t = new.tiles[_find(new, op.id)]
            was_dated = _has_date(t.query, layer)
            t.query = op.query
            # keep the user's chosen mark only while the kind of grouping (by date or not) is unchanged
            keep = t.chart.mark in EDIT_MARKS and was_dated == _has_date(op.query, layer)
            hint = t.chart.mark if keep else None
            auto = choose_chart(op.query, layer, 1 if not op.query.dimensions else 2, hint)
            t.chart = auto.model_copy(update={"title": t.chart.title or auto.title})
            touched.add(t.id)
        elif isinstance(op, SetLayouts):
            for tl in op.layouts:
                new.tiles[_find(new, tl.id)].layout = tl.layout
        elif isinstance(op, AddFilter):
            f = op.filter
            if f.type == "range":
                raise PatchError("numeric range filters are not supported yet")
            dim = layer.dimension(f.field)
            if dim is None:
                raise PatchError(f"cannot filter on '{f.field}': it is not a dimension of this dataset")
            if f.type == "daterange" and dim.kind != "temporal":
                raise PatchError(f"'{f.field}' is not a date column")
            if f.type in ("select", "multiselect") and dim.kind == "temporal":
                raise PatchError(f"'{f.field}' is a date: use a date range filter")
            if any(x.id == f.id for x in new.filters):
                raise PatchError(f"filter {f.id} already exists")
            if any(x.field == f.field for x in new.filters):
                raise PatchError(f"there is already a filter on '{f.field}'")
            _check_default(f)
            new.filters.append(f)
        elif isinstance(op, RemoveFilter):
            if not any(x.id == op.id for x in new.filters):
                raise PatchError(f"no filter {op.id}")
            new.filters = [x for x in new.filters if x.id != op.id]
        elif isinstance(op, SetFilterDefault):
            f = next((x for x in new.filters if x.id == op.id), None)
            if f is None:
                raise PatchError(f"no filter {op.id}")
            f.default = op.value
            _check_default(f)
    for t in new.tiles:
        if t.id in touched:
            _check_tile(t, layer)
    try:  # full structural validation (limits, uniqueness the model can't express)
        new = DashboardSpec.model_validate(new.model_dump())
    except ValueError as e:
        raise PatchError(f"spec would be invalid: {str(e).splitlines()[0]}") from e
    ids = [t.id for t in new.tiles]
    if len(set(ids)) != len(ids):
        raise PatchError("tile ids must be unique")
    return new


def _check_default(f: FilterSpec) -> None:
    v = f.default
    if v is None:
        return
    if f.type == "select" and isinstance(v, list):
        raise PatchError("a select filter takes a single value")
    if f.type == "daterange" and not (isinstance(v, list) and len(v) == 2):
        raise PatchError("a date range default is [from, to]")
    if f.type == "multiselect" and not isinstance(v, list):
        raise PatchError("a multiselect default is a list")
