"""Typed cleaning operations. The LLM only selects and parameterises these; execution is deterministic.

Runs in a trusted in-memory DuckDB (same trust level as ingest, outside the query sandbox), so every
identifier is quoted and every literal escaped here, never trusted from the caller."""
import re
from pathlib import Path
from typing import Annotated, Any, Literal

import duckdb
from pydantic import BaseModel, Field, TypeAdapter

from ..duck import locked_connection
from ..ingest import snake

DATE_FORMATS = ["%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%d/%m/%Y", "%d-%m-%Y", "%m-%d-%Y",
                "%d-%b-%Y", "%d %b %Y", "%b %d, %Y", "%B %d, %Y", "%d.%m.%Y", "%Y.%m.%d"]
_FMT_OK = re.compile(r"^[%A-Za-z0-9 /\-.:,]{2,30}$")
_DTYPE_OK = re.compile(r"^[A-Z0-9_(), ]+$")
_INT = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UBIGINT", "UINTEGER", "USMALLINT", "UTINYINT")
_NUM = (*_INT, "FLOAT", "DOUBLE", "DECIMAL")
MAX_MAPPING = 500
Schema = list[tuple[str, str]]


class OpError(ValueError):
    """The op is invalid for this dataset (unknown column, wrong type, bad parameter)."""


def q(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def lit(v: str) -> str:
    if "\x00" in v:
        raise OpError("value contains a NUL character")
    return "'" + v.replace("'", "''") + "'"


def _is_text(dtype: str) -> bool:
    return dtype.upper().startswith("VARCHAR")


def _is_num(dtype: str) -> bool:
    return dtype.upper().startswith(_NUM)


def _is_int(dtype: str) -> bool:
    return dtype.upper().startswith(_INT)


def _dtype(schema: Schema, col: str) -> str:
    for n, d in schema:
        if n == col:
            return d
    raise OpError(f"unknown column '{col}'")


class _Op(BaseModel):
    """Base: column-wise ops override `cell`; structural ops override `query`."""

    def check(self, schema: Schema) -> None: ...

    def describe(self) -> str:
        raise NotImplementedError

    def cell(self, schema: Schema) -> tuple[str, str] | None:
        """(column, new SQL expression over `src`) for ops that rewrite a single column in place."""
        return None

    def query(self, schema: Schema) -> str:
        c = self.cell(schema)
        assert c is not None
        col, expr = c
        sel = ", ".join(f"{expr} AS {q(n)}" if n == col else q(n) for n, _ in schema)
        return f"SELECT {sel} FROM src"


class ParseDate(_Op):
    op: Literal["parse_date"] = "parse_date"
    column: str
    formats: list[str] = []

    def check(self, schema: Schema) -> None:
        _dtype(schema, self.column)
        for f in self.formats:
            if not _FMT_OK.match(f) or "%" not in f:
                raise OpError(f"unsupported date format '{f}'")

    def describe(self) -> str:
        f = ", ".join(self.formats) if self.formats else "common formats"
        return f"Parse '{self.column}' as a date ({f})"

    def cell(self, schema: Schema) -> tuple[str, str]:
        d = _dtype(schema, self.column).upper()
        if d.startswith(("DATE", "TIMESTAMP")):
            return self.column, f"CAST({q(self.column)} AS DATE)"
        fmts = self.formats or DATE_FORMATS
        base = f"TRIM(CAST({q(self.column)} AS VARCHAR))"
        parts = [f"CAST(TRY_STRPTIME({base}, {lit(f)}) AS DATE)" for f in fmts]
        return self.column, f"COALESCE({', '.join(parts)})"


class CastNumeric(_Op):
    op: Literal["cast_numeric"] = "cast_numeric"
    column: str
    strip_currency: bool = True

    def check(self, schema: Schema) -> None:
        _dtype(schema, self.column)

    def describe(self) -> str:
        extra = " (removing currency symbols and thousands separators)" if self.strip_currency else ""
        return f"Convert '{self.column}' to a number{extra}"

    def cell(self, schema: Schema) -> tuple[str, str]:
        if _is_num(_dtype(schema, self.column)):
            return self.column, f"CAST({q(self.column)} AS DOUBLE)"
        v = f"CAST({q(self.column)} AS VARCHAR)"
        v = f"REGEXP_REPLACE({v}, '[$,€£\\s]', '', 'g')" if self.strip_currency else f"TRIM({v})"
        return self.column, f"TRY_CAST({v} AS DOUBLE)"


class Trim(_Op):
    op: Literal["trim"] = "trim"
    column: str

    def check(self, schema: Schema) -> None:
        _dtype(schema, self.column)

    def describe(self) -> str:
        return f"Trim extra spaces in '{self.column}'"

    def cell(self, schema: Schema) -> tuple[str, str]:
        if not _is_text(_dtype(schema, self.column)):
            return self.column, q(self.column)  # already typed: nothing to trim (keeps replays tolerant)
        return self.column, f"REGEXP_REPLACE(TRIM({q(self.column)}), '\\s+', ' ', 'g')"


class MapValues(_Op):
    op: Literal["map_values"] = "map_values"
    column: str
    mapping: dict[str, str]

    def check(self, schema: Schema) -> None:
        _dtype(schema, self.column)
        if not self.mapping:
            raise OpError("mapping is empty")
        if len(self.mapping) > MAX_MAPPING:
            raise OpError(f"mapping has more than {MAX_MAPPING} entries")

    def describe(self) -> str:
        n = len(self.mapping)
        ex = "; ".join(f"'{a}' → '{b}'" for a, b in list(self.mapping.items())[:3])
        return f"Standardise {n} value{'s' if n != 1 else ''} in '{self.column}' ({ex}{'…' if n > 3 else ''})"

    def cell(self, schema: Schema) -> tuple[str, str]:
        if not _is_text(_dtype(schema, self.column)):
            return self.column, q(self.column)
        whens = " ".join(f"WHEN {lit(a)} THEN {lit(b)}" for a, b in self.mapping.items())
        return self.column, f"CASE {q(self.column)} {whens} ELSE {q(self.column)} END"


class FillNull(_Op):
    op: Literal["fill_null"] = "fill_null"
    column: str
    strategy: Literal["value", "zero", "mean", "median", "mode"]
    value: str | None = None

    def check(self, schema: Schema) -> None:
        d = _dtype(schema, self.column)
        if self.strategy in ("zero", "mean", "median") and not _is_num(d):
            raise OpError(f"'{self.strategy}' needs a numeric column; '{self.column}' is {d}")
        if self.strategy == "value" and self.value is None:
            raise OpError("strategy 'value' needs a value")
        if not _DTYPE_OK.match(d.upper()):
            raise OpError(f"unsupported column type {d}")

    def describe(self) -> str:
        how = {"zero": "0", "mean": "the mean", "median": "the median", "mode": "the most common value",
               "value": f"'{self.value}'"}[self.strategy]
        return f"Fill empty cells in '{self.column}' with {how}"

    def cell(self, schema: Schema) -> tuple[str, str]:
        d = _dtype(schema, self.column)
        c = q(self.column)
        if self.strategy == "zero":
            fill = f"CAST(0 AS {d})"
        elif self.strategy in ("mean", "median"):
            agg = "AVG" if self.strategy == "mean" else "MEDIAN"
            fill = f"(SELECT {'CAST(ROUND(' + agg + '(' + c + ')) AS ' + d + ')' if _is_int(d) else agg + '(' + c + ')'} FROM src)"
        elif self.strategy == "mode":
            fill = f"(SELECT {c} FROM src WHERE {c} IS NOT NULL GROUP BY 1 ORDER BY COUNT(*) DESC, 1 LIMIT 1)"
        else:
            fill = f"CAST({lit(self.value or '')} AS {d})"
        return self.column, f"COALESCE({c}, {fill})"


class Dedupe(_Op):
    op: Literal["dedupe"] = "dedupe"
    columns: list[str] = []

    def check(self, schema: Schema) -> None:
        for c in self.columns:
            _dtype(schema, c)

    def describe(self) -> str:
        return ("Remove rows that are exact duplicates" if not self.columns
                else f"Remove duplicate rows by {', '.join(self.columns)} (keeps one per key)")

    def query(self, schema: Schema) -> str:
        if not self.columns:
            return "SELECT DISTINCT * FROM src"
        keys = ", ".join(q(c) for c in self.columns)
        order = ", ".join(q(n) for n, _ in schema)
        return (f"SELECT * FROM src QUALIFY ROW_NUMBER() OVER (PARTITION BY {keys} ORDER BY {order}) = 1")


class SplitColumn(_Op):
    op: Literal["split_column"] = "split_column"
    column: str
    sep: str = Field(min_length=1, max_length=10)
    into: list[str] = Field(min_length=2, max_length=5)

    def check(self, schema: Schema) -> None:
        _dtype(schema, self.column)
        taken = {n for n, _ in schema}
        for n in self.into:
            if n in taken:
                raise OpError(f"column '{n}' already exists")
            taken.add(n)

    def describe(self) -> str:
        return f"Split '{self.column}' on '{self.sep}' into {', '.join(self.into)}"

    def query(self, schema: Schema) -> str:
        v = f"CAST({q(self.column)} AS VARCHAR)"
        parts = ", ".join(f"NULLIF(TRIM(SPLIT_PART({v}, {lit(self.sep)}, {i})), '') AS {q(n)}"
                          for i, n in enumerate(self.into, 1))
        return f"SELECT *, {parts} FROM src"


class Rename(_Op):
    op: Literal["rename"] = "rename"
    column: str
    to: str

    def check(self, schema: Schema) -> None:
        _dtype(schema, self.column)
        new = snake(self.to, set())
        if new != self.column and new in {n for n, _ in schema}:
            raise OpError(f"column '{new}' already exists")

    def describe(self) -> str:
        return f"Rename '{self.column}' to '{snake(self.to, set())}'"

    def query(self, schema: Schema) -> str:
        new = snake(self.to, set())
        return "SELECT " + ", ".join(f"{q(n)} AS {q(new)}" if n == self.column else q(n) for n, _ in schema) + " FROM src"


class DropColumn(_Op):
    op: Literal["drop_column"] = "drop_column"
    column: str

    def check(self, schema: Schema) -> None:
        _dtype(schema, self.column)
        if len(schema) < 2:
            raise OpError("cannot drop the only column")

    def describe(self) -> str:
        return f"Drop column '{self.column}'"

    def query(self, schema: Schema) -> str:
        return "SELECT " + ", ".join(q(n) for n, _ in schema if n != self.column) + " FROM src"


CleanOp = Annotated[
    ParseDate | CastNumeric | Trim | MapValues | FillNull | Dedupe | SplitColumn | Rename | DropColumn,
    Field(discriminator="op"),
]
OP_ADAPTER: TypeAdapter[Any] = TypeAdapter(CleanOp)


def parse_op(data: Any) -> _Op:
    return OP_ADAPTER.validate_python(data)


class Sample(BaseModel):
    column: str
    before: Any
    after: Any
    count: int = 1


class OpPreview(BaseModel):
    op: dict
    description: str
    affected_rows: int
    new_nulls: int = 0  # non-empty cells that became empty (data the op could not convert)
    rows_before: int
    rows_after: int
    columns_after: list[str]
    samples: list[Sample] = []


def _j(v: Any) -> Any:
    return v if v is None or isinstance(v, (int, float, str, bool)) else str(v)


def read_schema(path: Path) -> Schema:
    con = locked_connection([path])
    try:
        return [(r[0], r[1]) for r in con.execute(
            f"DESCRIBE SELECT * FROM read_parquet({lit(str(path))})").fetchall()]
    finally:
        con.close()


def run_op(src: Path, dst: Path, op: _Op, samples_n: int = 5) -> OpPreview:
    """Apply `op` to the Parquet at `src`, write the result to `dst`, and describe what changed."""
    con = locked_connection([src], writable_dirs=[dst.parent])
    try:
        con.execute(f"CREATE VIEW src AS SELECT * FROM read_parquet({lit(str(src))})")
        schema = [(r[0], r[1]) for r in con.execute("DESCRIBE SELECT * FROM src").fetchall()]
        op.check(schema)
        sql = op.query(schema)
        rows_before = con.execute("SELECT COUNT(*) FROM src").fetchone()[0]
        dst.parent.mkdir(parents=True, exist_ok=True)
        con.execute(f"COPY ({sql}) TO {lit(str(dst))} (FORMAT PARQUET)")
        after = [(r[0], r[1]) for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet({lit(str(dst))})").fetchall()]
        rows_after = con.execute(f"SELECT COUNT(*) FROM read_parquet({lit(str(dst))})").fetchone()[0]
        affected, new_nulls, samples = 0, 0, []
        cell = op.cell(schema)
        if cell is not None:
            col, expr = cell
            c = q(col)
            new_dtype = dict(after)[col]
            old_dtype = dict(schema)[col]
            changed = f"CAST({c} AS VARCHAR) IS DISTINCT FROM CAST(({expr}) AS VARCHAR)"
            if new_dtype != old_dtype:
                changed = f"{c} IS NOT NULL"  # a type change touches every non-empty cell
            affected, new_nulls = con.execute(
                f"SELECT COUNT(*) FILTER (WHERE {changed}), "
                f"COUNT(*) FILTER (WHERE {c} IS NOT NULL AND ({expr}) IS NULL) FROM src").fetchone()
            for b, a, n in con.execute(
                f"SELECT {c}, ({expr}) AS a, COUNT(*) FROM src WHERE {changed} "
                f"GROUP BY 1, 2 ORDER BY 3 DESC, 1 LIMIT {samples_n}").fetchall():
                samples.append(Sample(column=col, before=_j(b), after=_j(a), count=n))
        elif isinstance(op, Dedupe):
            affected = rows_before - rows_after
            if affected:
                cols = op.columns or [n for n, _ in schema]
                keys = ", ".join(q(k) for k in cols)
                for r in con.execute(
                    f"SELECT {keys}, COUNT(*) FROM src GROUP BY {keys} HAVING COUNT(*) > 1 "
                    f"ORDER BY COUNT(*) DESC LIMIT {samples_n}").fetchall():
                    samples.append(Sample(column=", ".join(cols), before=" | ".join(str(_j(v)) for v in r[:-1]),
                                          after=f"kept 1 of {r[-1]}", count=r[-1] - 1))
        else:
            affected = rows_after
        return OpPreview(op=op.model_dump(), description=op.describe(), affected_rows=int(affected),
                         new_nulls=int(new_nulls), rows_before=int(rows_before), rows_after=int(rows_after),
                         columns_after=[n for n, _ in after], samples=samples)
    except duckdb.Error as e:
        raise OpError(f"{op.describe()} failed: {str(e).splitlines()[0]}") from e
    finally:
        con.close()


def preview_chain(src: Path, ops: list[_Op], workdir: Path) -> tuple[list[OpPreview], list[tuple[_Op, str]]]:
    """Apply ops in sequence (each sees the effect of the earlier ones). Ops that fail are skipped and reported."""
    workdir.mkdir(parents=True, exist_ok=True)
    cur, out, skipped = src, [], []
    for i, op in enumerate(ops):
        dst = workdir / f"chain_{i}.parquet"
        try:
            out.append(run_op(cur, dst, op))
            cur = dst
        except OpError as e:
            skipped.append((op, str(e)))
    return out, skipped
