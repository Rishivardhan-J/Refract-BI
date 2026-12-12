"""CSV/Excel -> Parquet. Trusted code path: runs outside the query sandbox."""
import contextlib
import re
import tempfile
from pathlib import Path

import duckdb
import polars as pl

from ..config import settings
from .duck import locked_connection


class IngestError(ValueError):
    pass


def snake(name: str, taken: set[str]) -> str:
    s = re.sub(r"[^0-9a-zA-Z]+", "_", name.strip()).strip("_").lower() or "col"
    if s[0].isdigit():
        s = f"c_{s}"
    s = s[:60]
    base, i = s, 2
    while s in taken:
        s = f"{base}_{i}"
        i += 1
    taken.add(s)
    return s


def table_name(filename: str) -> str:
    stem = Path(filename).stem
    return snake(stem, set()) or "data"


def _to_utf8(raw: bytes) -> bytes:
    """DuckDB reads UTF-8; transcode UTF-16 / Latin-1 inputs."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16").encode("utf-8")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:]
    try:
        raw.decode("utf-8")
        return raw
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace").encode("utf-8")


def _write_parquet(con: duckdb.DuckDBPyConnection, src: str, out: Path) -> None:
    cols = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {src}").fetchall()]
    taken: set[str] = set()
    sel = ", ".join(
        f'"{c.replace(chr(34), chr(34) * 2)}" AS "{snake(c, taken)}"' for c in cols
    )
    con.execute(f"COPY (SELECT {sel} FROM {src}) TO '{out}' (FORMAT PARQUET)")


def ingest_bytes(raw: bytes, filename: str, out: Path) -> int:
    """Convert an upload to Parquet at `out`; returns row count."""
    if len(raw) > settings.max_upload_mb * 1024 * 1024:
        raise IngestError(f"file exceeds {settings.max_upload_mb} MB limit")
    if not raw:
        raise IngestError("file is empty")
    ext = Path(filename).suffix.lower()
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.TemporaryDirectory()
    con = locked_connection(writable_dirs=[Path(tmp.name), out.parent])  # only the scratch dir and the output dir
    try:
        with contextlib.nullcontext(tmp.name) as td:
            if ext in (".csv", ".tsv", ".txt"):
                src_path = Path(td) / "in.csv"
                src_path.write_bytes(_to_utf8(raw))
                delim = "\t" if ext == ".tsv" else None
                opts = "sample_size=-1, ignore_errors=true" + (f", delim='{delim}'" if delim else "")
                _write_parquet(con, f"read_csv('{src_path}', {opts})", out)
            elif ext in (".xlsx", ".xls"):
                src_path = Path(td) / f"in{ext}"
                src_path.write_bytes(raw)
                try:
                    df = pl.read_excel(src_path, engine="calamine")
                except Exception as e:
                    raise IngestError(f"could not read Excel file: {e}") from e
                pq = Path(td) / "tmp.parquet"
                df.write_parquet(pq)
                _write_parquet(con, f"read_parquet('{pq}')", out)
            else:
                raise IngestError("unsupported file type (use .csv, .tsv, .xlsx)")
        n = con.execute(f"SELECT COUNT(*) FROM read_parquet('{out}')").fetchone()[0]
    except duckdb.Error as e:
        raise IngestError(f"could not parse file: {e}") from e
    finally:
        con.close()
        tmp.cleanup()
    if n == 0:
        raise IngestError("file has no data rows")
    return int(n)
