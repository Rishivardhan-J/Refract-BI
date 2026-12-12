"""Sandbox worker process: runs already-validated SQL in a locked-down DuckDB connection.

The parent validates the SQL, sends it here, and kills this process if it overruns, so a runaway query cannot
hold the API hostage and a DuckDB bug cannot corrupt the API's own memory."""
import tempfile
from multiprocessing.connection import Connection
from pathlib import Path

import duckdb


def _lit(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def open_locked(datasets: dict[str, str], memory_limit: str, temp_dir: str) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(":memory:")
    for name, path in datasets.items():  # register data first, then lock everything down
        con.execute(f'CREATE VIEW "{name.replace(chr(34), chr(34) * 2)}" AS SELECT * FROM read_parquet({_lit(path)})')
    con.execute("SET autoinstall_known_extensions=false")
    con.execute("SET autoload_known_extensions=false")
    con.execute(f"SET memory_limit={_lit(memory_limit)}")
    con.execute("SET threads=2")
    con.execute(f"SET temp_directory={_lit(temp_dir)}")
    con.execute("SET max_temp_directory_size='2GB'")
    con.execute(f"SET allowed_paths=[{', '.join(_lit(p) for p in datasets.values())}]")
    con.execute(f"SET allowed_directories=[{_lit(temp_dir)}]")
    con.execute("SET enable_external_access=false")
    con.execute("SET lock_configuration=true")
    return con


def execute(sql: str, datasets: dict[str, str], memory_limit: str, row_limit: int, temp_dir: str):
    con = open_locked(datasets, memory_limit, temp_dir)
    try:
        cur = con.execute(sql)
        rows = cur.fetchmany(row_limit + 1)
        cols = [d[0] for d in cur.description]
    finally:
        con.close()
    return cols, rows[:row_limit], len(rows) > row_limit


def main(conn: Connection) -> None:
    with tempfile.TemporaryDirectory(prefix="refract-sbx-") as tmp:
        conn.send(("ready", Path(tmp).name))
        while True:
            try:
                msg = conn.recv()
            except (EOFError, OSError):
                return
            if msg is None:
                return
            sql, datasets, memory_limit, row_limit = msg
            try:
                conn.send(("ok", execute(sql, datasets, memory_limit, row_limit, tmp)))
            except duckdb.Error as e:
                conn.send(("db_error", f"{type(e).__name__}: {e}"))
            except Exception as e:
                conn.send(("error", f"{type(e).__name__}: {e}"))


if __name__ == "__main__":
    import sys

    main(Connection(int(sys.argv[1])))
