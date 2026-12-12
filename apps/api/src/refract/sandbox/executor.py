"""Run validated SQL against dataset Parquet files in a locked-down DuckDB connection.

By default queries run in a small pool of worker *processes* (`sandbox/worker.py`). A query that overruns the
timeout gets its worker killed and replaced (a hard stop, unlike `interrupt()`), and a crash in DuckDB cannot take
the API down. `REFRACT_SANDBOX_MODE=inline` keeps the old in-process behaviour for debugging."""
import atexit
import contextlib
import logging
import queue
import socket
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from multiprocessing.connection import Connection
from pathlib import Path

import duckdb

from ..config import settings
from .validator import SQLValidationError, validate_select
from .worker import execute as _execute

log = logging.getLogger(__name__)


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    truncated: bool


class QueryTimeout(RuntimeError):
    pass


class SandboxBusy(RuntimeError):
    pass


class SandboxError(RuntimeError):
    pass


class _Worker:
    """A sandbox worker: a plain subprocess (not multiprocessing) so callers' __main__ is never re-imported."""

    def __init__(self) -> None:
        parent_sock, child_sock = socket.socketpair()
        try:
            self.proc = subprocess.Popen(
                [sys.executable, "-m", "refract.sandbox.worker", str(child_sock.fileno())],
                pass_fds=[child_sock.fileno()], stdin=subprocess.DEVNULL, close_fds=True)
        finally:
            child_sock.close()
        self.parent = Connection(parent_sock.detach())
        if not self.parent.poll(30):
            self.kill()
            raise SandboxError("sandbox worker did not start")
        try:
            self.parent.recv()  # ("ready", ...)
        except (EOFError, OSError) as e:
            self.kill()
            raise SandboxError("sandbox worker failed to start") from e

    def alive(self) -> bool:
        return self.proc.poll() is None

    def kill(self) -> None:
        with contextlib.suppress(Exception):
            self.proc.kill()
            self.proc.wait(timeout=3)
        with contextlib.suppress(Exception):
            self.parent.close()


class SandboxPool:
    def __init__(self, size: int) -> None:
        self._idle: queue.LifoQueue[_Worker | None] = queue.LifoQueue()
        for _ in range(size):
            self._idle.put(None)  # None = a slot whose worker is started on first use
        self.size = size
        self.kills = 0

    def _acquire(self) -> _Worker:
        try:
            slot = self._idle.get(timeout=settings.sandbox_queue_timeout_s)
        except queue.Empty as e:
            raise SandboxBusy("the query engine is busy; try again in a moment") from e
        if slot is not None and slot.alive():
            return slot
        if slot is not None:
            slot.kill()
        try:
            return _Worker()
        except BaseException:
            self._idle.put(None)
            raise

    def run(self, sql: str, datasets: dict[str, str]) -> QueryResult:
        w = self._acquire()
        ok = False
        try:
            w.parent.send((sql, datasets, settings.duckdb_memory_limit, settings.query_row_limit))
            if not w.parent.poll(settings.query_timeout_s + 0.5):
                self.kills += 1
                log.warning("sandbox query exceeded %ss; killing its worker", settings.query_timeout_s)
                raise QueryTimeout(f"query exceeded {settings.query_timeout_s}s")
            kind, payload = w.parent.recv()
            ok = True
        except (EOFError, OSError, BrokenPipeError) as e:
            raise SandboxError("the query engine crashed on this query") from e
        finally:
            if ok:
                self._idle.put(w)
            else:
                w.kill()
                self._idle.put(None)
        if kind == "ok":
            cols, rows, truncated = payload
            return QueryResult(cols, rows, truncated)
        if "Interrupt" in str(payload) or "timed out" in str(payload):
            raise QueryTimeout(f"query exceeded {settings.query_timeout_s}s")
        raise duckdb.Error(str(payload))

    def ping(self) -> bool:
        try:
            return self.run("SELECT 1", {}).rows == [(1,)]
        except Exception:
            return False

    def close(self) -> None:
        while True:
            try:
                w = self._idle.get_nowait()
            except queue.Empty:
                return
            if w is not None:
                with contextlib.suppress(Exception):
                    w.parent.send(None)
                w.kill()


_POOL: SandboxPool | None = None
_POOL_LOCK = threading.Lock()


def pool() -> SandboxPool:
    global _POOL
    with _POOL_LOCK:
        if _POOL is None:
            _POOL = SandboxPool(max(1, settings.sandbox_workers))
            atexit.register(_POOL.close)
        return _POOL


def _run_inline(sql: str, datasets: dict[str, Path]) -> QueryResult:
    # Interrupt-based timeout: a soft stop, kept for debugging only.
    from .worker import open_locked

    timer_con: list = []
    with tempfile.TemporaryDirectory(prefix="refract-sbx-") as tmp:
        con = open_locked({n: str(p) for n, p in datasets.items()}, settings.duckdb_memory_limit, tmp)
        timer_con.append(con)
        timer = threading.Timer(settings.query_timeout_s, con.interrupt)
        timer.start()
        try:
            cur = con.execute(sql)
            limit = settings.query_row_limit
            rows = cur.fetchmany(limit + 1)
            cols = [d[0] for d in cur.description]
        except duckdb.InterruptException as e:
            raise QueryTimeout(f"query exceeded {settings.query_timeout_s}s") from e
        finally:
            timer.cancel()
            con.close()
    return QueryResult(cols, rows[:limit], truncated=len(rows) > limit)


def run_query(sql: str, datasets: dict[str, Path]) -> QueryResult:
    """Validate then execute `sql`. datasets maps view name -> Parquet path."""
    safe_sql = validate_select(sql, {n.lower() for n in datasets})
    if settings.sandbox_mode == "inline":
        return _run_inline(safe_sql, datasets)
    return pool().run(safe_sql, {n: str(p) for n, p in datasets.items()})


def sandbox_ready() -> bool:
    return settings.sandbox_mode == "inline" or pool().ping()


__all__ = [
    "QueryResult",
    "QueryTimeout",
    "SQLValidationError",
    "SandboxBusy",
    "SandboxError",
    "_execute",
    "run_query",
    "sandbox_ready",
]
