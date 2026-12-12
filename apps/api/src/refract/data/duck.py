"""Helpers for the *trusted* DuckDB connections (profiling, ingest, cleaning). These run our own SQL over our own
files, not model-written SQL, but they still get the lockdown: no extension auto-loading, no network, and only
the files they were handed. Model-written SQL goes through `sandbox/` instead."""
from pathlib import Path

import duckdb


def quote_literal(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def quote_ident(s: str) -> str:
    return '"' + s.replace('"', '""') + '"'


def locked_connection(readable: list[Path] | None = None, *,
                      writable_dirs: list[Path] | None = None) -> duckdb.DuckDBPyConnection:
    """In-memory connection with extension loading and external (network) access off. `readable` files and
    `writable_dirs` (for COPY ... TO and temp files) are the only paths it may touch."""
    con = duckdb.connect(":memory:")
    con.execute("SET autoinstall_known_extensions=false")
    con.execute("SET autoload_known_extensions=false")
    con.execute("SET threads=2")
    allowed = [str(p) for p in (readable or [])]
    dirs = [str(d) for d in (writable_dirs or [])]
    if allowed:
        con.execute(f"SET allowed_paths=[{', '.join(quote_literal(a) for a in allowed)}]")
    if dirs:
        con.execute(f"SET allowed_directories=[{', '.join(quote_literal(a) for a in dirs)}]")
    con.execute("SET enable_external_access=false")
    con.execute("SET lock_configuration=true")
    return con
