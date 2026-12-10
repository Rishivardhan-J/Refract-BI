"""Query IR + semantic layer -> DuckDB SQL. Correct by construction: only layer-defined
metrics/dimensions are expressible, identifiers are quoted, literals are escaped."""
from dataclasses import dataclass

from ..spec import QueryIR
from .semantic import Metric, SemanticLayer

GRAIN = {"day", "week", "month", "quarter", "year"}


class CompileError(ValueError):
    pass


@dataclass
class Compiled:
    sql: str
    columns: list[str]  # output column names in order
    explanation: list[str]  # plain-English description of the logic


def _q(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def _lit(v: object) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return repr(v)
    return "'" + str(v).replace("'", "''") + "'"


def _metric_expr(m: Metric) -> str:
    if m.agg == "count" and m.column is None:
        return "COUNT(*)"
    if m.column is None:
        raise CompileError(f"metric {m.name} needs a column")
    c = _q(m.column)
    return {
        "sum": f"SUM({c})", "avg": f"AVG({c})", "count": f"COUNT({c})",
        "min": f"MIN({c})", "max": f"MAX({c})", "count_distinct": f"COUNT(DISTINCT {c})",
    }[m.agg]


def compile_ir(ir: QueryIR, layer: SemanticLayer) -> Compiled:
    select: list[str] = []
    cols: list[str] = []
    notes: list[str] = []
    group: list[str] = []

    for d in ir.dimensions:
        dim = layer.dimension(d)
        if dim is None:
            raise CompileError(f"unknown dimension: {d}")
        if dim.kind == "temporal" and ir.time_grain:
            if ir.time_grain not in GRAIN:
                raise CompileError(f"bad time grain: {ir.time_grain}")
            select.append(f"DATE_TRUNC('{ir.time_grain}', {_q(d)}) AS {_q(d)}")
            notes.append(f"Grouped {dim.label} by {ir.time_grain}")
        else:
            select.append(_q(d))
            notes.append(f"Grouped by {dim.label}")
        cols.append(d)
        group.append(str(len(select)))

    for mname in ir.metrics:
        m = layer.metric(mname)
        if m is None:
            raise CompileError(f"unknown metric: {mname}")
        select.append(f"{_metric_expr(m)} AS {_q(mname)}")
        cols.append(mname)
        notes.append(f"{m.label} = {_metric_expr(m).replace(chr(34), '')}")

    where: list[str] = []
    for f in ir.filters:
        dim = layer.dimension(f.field)
        if dim is None:
            raise CompileError(f"cannot filter on unknown field: {f.field}")
        c, v = _q(f.field), f.value
        if f.op in ("eq", "neq"):
            if isinstance(v, list) or v is None:
                raise CompileError(f"{f.op} needs a single value")
            where.append(f"{c} {'=' if f.op == 'eq' else '<>'} {_lit(v)}")
        elif f.op == "in":
            if not isinstance(v, list) or not v:
                raise CompileError("in needs a non-empty list")
            where.append(f"{c} IN ({', '.join(_lit(x) for x in v)})")
        elif f.op == "between":
            if not isinstance(v, list) or len(v) != 2:
                raise CompileError("between needs [low, high]")
            where.append(f"{c} BETWEEN {_lit(v[0])} AND {_lit(v[1])}")
        elif f.op in ("gte", "lte"):
            if isinstance(v, list) or v is None:
                raise CompileError(f"{f.op} needs a single value")
            where.append(f"{c} {'>=' if f.op == 'gte' else '<='} {_lit(v)}")
        elif f.op == "contains":
            where.append(f"CAST({c} AS VARCHAR) ILIKE {_lit('%' + str(v) + '%')}")
        notes.append(f"Filter: {dim.label} {f.op} {v}")

    order: list[str] = []
    for s in ir.sort:
        if s.by not in cols:
            raise CompileError(f"cannot sort by {s.by}: not in output")
        order.append(f"{_q(s.by)} {s.dir.upper()}")
    if not order:
        temporal = [d for d in ir.dimensions if (layer.dimension(d) or None) and layer.dimension(d).kind == "temporal"]
        if temporal:
            order.append(f"{_q(temporal[0])} ASC")
        elif ir.dimensions:
            order.append(f"{_q(ir.metrics[0])} DESC")

    sql = f"SELECT {', '.join(select)}\nFROM {_q(layer.table)}"
    if where:
        sql += "\nWHERE " + " AND ".join(where)
    if group:
        sql += "\nGROUP BY " + ", ".join(group)
    if order:
        sql += "\nORDER BY " + ", ".join(order)
    sql += f"\nLIMIT {int(ir.limit)}"
    return Compiled(sql=sql, columns=cols, explanation=notes)
