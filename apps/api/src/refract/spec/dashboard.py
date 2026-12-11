"""Dashboard spec v0 — the single source of truth.

Pydantic models here generate JSON Schema (packages/spec/dashboard.schema.json),
which the web app turns into Zod/TS types. Tiles store a Query IR, not SQL.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

SPEC_VERSION = "0"

Mark = Literal["bar", "line", "area", "scatter", "kpi", "table", "histogram", "heatmap"]
FilterOp = Literal["eq", "neq", "in", "between", "gte", "lte", "contains"]
Ident = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", max_length=64)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IRFilter(_Strict):
    field: Ident
    op: FilterOp
    value: str | int | float | bool | list[str | int | float] | None = None


class IRSort(_Strict):
    by: Ident
    dir: Literal["asc", "desc"] = "desc"


class QueryIR(_Strict):
    """Typed query intermediate representation compiled to DuckDB SQL."""

    metrics: list[Ident] = Field(min_length=1, max_length=8)
    dimensions: list[Ident] = Field(default_factory=list, max_length=4)
    filters: list[IRFilter] = Field(default_factory=list, max_length=20)
    sort: list[IRSort] = Field(default_factory=list, max_length=4)
    time_grain: Literal["day", "week", "month", "quarter", "year"] | None = None
    limit: int = Field(default=1000, ge=1, le=10_000)


class ChartSpec(_Strict):
    mark: Mark
    x: Ident | None = None
    y: Ident | None = None
    color: Ident | None = None
    title: str | None = Field(default=None, max_length=120)


class Layout(_Strict):
    x: int = Field(default=0, ge=0, le=11)
    y: int = Field(default=0, ge=0)
    w: int = Field(default=6, ge=1, le=12)
    h: int = Field(default=4, ge=1, le=24)


class TileSpec(_Strict):
    id: Ident
    query: QueryIR
    chart: ChartSpec
    layout: Layout = Field(default_factory=Layout)
    question: str | None = Field(default=None, max_length=500)  # the question this tile was pinned from


FilterValue = str | int | float | list[str | int | float | None] | None


class FilterSpec(_Strict):
    id: Ident
    field: Ident
    type: Literal["select", "multiselect", "daterange", "range"]
    label: str | None = Field(default=None, max_length=60)
    default: FilterValue = None  # starting value (daterange: [low, high])


class DashboardSpec(_Strict):
    version: Literal["0"] = SPEC_VERSION
    title: str = Field(max_length=120)
    filters: list[FilterSpec] = Field(default_factory=list, max_length=12)
    tiles: list[TileSpec] = Field(default_factory=list, max_length=24)
