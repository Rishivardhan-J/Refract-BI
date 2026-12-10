"""Run validated SQL against dataset Parquet files in a locked-down DuckDB connection."""

import threading
from dataclasses import dataclass
from pathlib import Path

import duckdb

from ..config import settings
from .validator import SQLValidationError, validate_select


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    truncated: bool


class QueryTimeout(RuntimeError):
    pass


def _open(datasets: dict[str, Path]) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(":memory:")
    # Register data first, then lock everything down.
    for name, path in datasets.items():
        safe = str(path).replace("'", "''")
        con.execute(f'CREATE VIEW "{name}" AS SELECT * FROM read_parquet(\'{safe}\')')
    con.execute("SET autoinstall_known_extensions=false")
    con.execute("SET autoload_known_extensions=false")
    con.execute(f"SET memory_limit='{settings.duckdb_memory_limit}'")
    con.execute("SET threads=2")
    allowed = ", ".join("'" + str(p).replace("'", "''") + "'" for p in datasets.values())
    con.execute(f"SET allowed_paths=[{allowed}]")
    con.execute("SET enable_external_access=false")
    con.execute("SET lock_configuration=true")
    return con


def run_query(sql: str, datasets: dict[str, Path]) -> QueryResult:
    """Validate then execute `sql`. datasets maps view name -> Parquet path."""
    safe_sql = validate_select(sql, {n.lower() for n in datasets})
    con = _open(datasets)
    timer = threading.Timer(settings.query_timeout_s, con.interrupt)
    timer.start()
    try:
        cur = con.execute(safe_sql)
        limit = settings.query_row_limit
        rows = cur.fetchmany(limit + 1)
        cols = [d[0] for d in cur.description]
    except duckdb.InterruptException as e:
        raise QueryTimeout(f"query exceeded {settings.query_timeout_s}s") from e
    finally:
        timer.cancel()
        con.close()
    return QueryResult(cols, rows[:limit], truncated=len(rows) > limit)


__all__ = ["QueryResult", "QueryTimeout", "SQLValidationError", "run_query"]
