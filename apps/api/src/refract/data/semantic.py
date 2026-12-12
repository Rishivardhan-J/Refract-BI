"""Semantic layer: named metrics and dimensions over a dataset. Inferred, then user-confirmable."""
import re
from typing import Literal

from pydantic import BaseModel

from ..spec import QueryIR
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
    private: bool = False  # example values must not be sent to a model (personal data, or hidden by the owner)


MAX_RESOLVED = 200


def normalize_question(q: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", q.lower()))


class Resolved(BaseModel):
    """An interpretation the user picked in the refraction view; replayed for the same question."""

    question: str  # normalized
    ir: QueryIR
    mark_hint: str | None = None


class SemanticLayer(BaseModel):
    table: str
    time_column: str | None = None
    metrics: list[Metric]
    dimensions: list[Dimension]
    confirmed: bool = False
    resolved: list[Resolved] = []

    def metric(self, name: str) -> Metric | None:
        return next((m for m in self.metrics if m.name == name), None)

    def dimension(self, name: str) -> Dimension | None:
        return next((d for d in self.dimensions if d.name == name), None)

    def lookup(self, question: str) -> Resolved | None:
        key = normalize_question(question)
        return next((r for r in self.resolved if r.question == key), None)

    def remember(self, question: str, ir: QueryIR, mark_hint: str | None = None,
                 term: str | None = None) -> None:
        """Persist a user's choice. If the ambiguous `term` is known, make it a lead synonym of the
        chosen metric and drop it from the others, so similar questions resolve the same way."""
        key = normalize_question(question)
        self.resolved = [r for r in self.resolved if r.question != key]
        self.resolved.append(Resolved(question=key, ir=ir, mark_hint=mark_hint))
        del self.resolved[:-MAX_RESOLVED]
        t = (term or "").strip().lower()
        if t and ir.metrics:
            for m in self.metrics:
                m.synonyms = [x for x in m.synonyms if x.lower() != t]
                if m.name == ir.metrics[0]:
                    m.synonyms.insert(0, t)


def apply_privacy(layer: SemanticLayer, profile: DatasetProfile, privacy: dict[str, bool]) -> SemanticLayer:
    """Keep each dimension's `private` flag in step with the profile's PII flags and the owner's choices."""
    from .pii import hidden_columns

    hidden = hidden_columns(profile.columns, privacy)
    for d in layer.dimensions:
        d.private = d.name in hidden
    return layer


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
            dims.append(Dimension(name=c.name, label=_label(c.name), kind=c.kind, private=bool(c.pii),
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
