"""Semantic layer: named metrics and dimensions over a dataset. Inferred, then user-confirmable."""
from typing import Literal

from pydantic import BaseModel

from .profile import DatasetProfile

Agg = Literal["sum", "avg", "count", "min", "max", "count_distinct"]


class Metric(BaseModel):
    name: str  # identifier used in Query IR
    label: str
    agg: Agg
    column: str | None = None  # None => COUNT(*)
    synonyms: list[str] = []


class Dimension(BaseModel):
    name: str  # == column name
    label: str
    kind: Literal["categorical", "temporal", "boolean"]
    sample_values: list[str] = []


class SemanticLayer(BaseModel):
    table: str
    time_column: str | None = None
    metrics: list[Metric]
    dimensions: list[Dimension]
    confirmed: bool = False

    def metric(self, name: str) -> Metric | None:
        return next((m for m in self.metrics if m.name == name), None)

    def dimension(self, name: str) -> Dimension | None:
        return next((d for d in self.dimensions if d.name == name), None)


def _label(col: str) -> str:
    return col.replace("_", " ")


def infer_semantic_layer(table: str, profile: DatasetProfile) -> SemanticLayer:
    metrics = [Metric(name="row_count", label="Number of rows", agg="count",
                      synonyms=["count", "number", "how many", "orders", "records", "rows"])]
    dims: list[Dimension] = []
    time_col: str | None = None
    for c in profile.columns:
        if c.kind == "temporal":
            time_col = time_col or c.name
            dims.append(Dimension(name=c.name, label=_label(c.name), kind="temporal"))
        elif c.kind in ("categorical", "boolean") and not c.looks_like_id:
            dims.append(Dimension(name=c.name, label=_label(c.name), kind=c.kind,
                                  sample_values=[str(v) for v in c.top_values]))
        elif c.kind == "numeric" and not c.looks_like_id:
            lab = _label(c.name)
            metrics.append(Metric(name=f"total_{c.name}", label=f"Total {lab}", agg="sum",
                                  column=c.name, synonyms=[lab, f"total {lab}", "sum", "revenue" if c.name in ("amount", "revenue", "sales") else lab]))
            metrics.append(Metric(name=f"avg_{c.name}", label=f"Average {lab}", agg="avg",
                                  column=c.name, synonyms=[f"average {lab}", f"avg {lab}", "mean", "average"]))
        elif c.looks_like_id:
            metrics.append(Metric(name=f"distinct_{c.name}", label=f"Distinct {_label(c.name)}",
                                  agg="count_distinct", column=c.name, synonyms=[f"unique {_label(c.name)}"]))
    return SemanticLayer(table=table, time_column=time_col, metrics=metrics, dimensions=dims)
