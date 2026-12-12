"""Run store with resumable event streams (ids are monotonically increasing).

Live runs stream from memory; every run is also written to the database when it is created and again when it ends,
so finished runs (and pending refraction choices) survive an API restart. Runs are scoped to a workspace.

Durability (P6): a run executes on a bounded pool, its row carries a heartbeat, and a sweeper atomically *claims*
runs whose owner stopped beating (crash or restart) and re-runs them from their stored request. Runs last seconds and
are deterministic given their inputs, so a safe re-run replaces a graph checkpointer: no half-state to corrupt."""
import asyncio
import logging
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa

from ..config import settings
from ..db import session
from ..db.engine import now_iso
from ..db.models import RunRow
from ..llm import current_budget

log = logging.getLogger(__name__)
TERMINAL = ("answer", "why", "clarify", "refract", "error")


@dataclass
class Event:
    id: int
    type: str
    data: dict[str, Any]


@dataclass
class Run:
    id: str
    dataset_id: str
    question: str
    workspace_id: str = ""
    events: list[Event] = field(default_factory=list)
    done: bool = False
    candidates: list[dict[str, Any]] = field(default_factory=list)  # set when the run ends in refraction
    ambiguous_term: str | None = None
    created: float = field(default_factory=time.time)
    cost_usd: float = 0.0
    tokens: int = 0
    kind: str = "ask"  # ask | why
    request: dict[str, Any] | None = None  # what a re-run needs (None: not resumable)
    attempts: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def emit(self, type_: str, **data: Any) -> None:
        if type_ in ("answer", "why", "refract", "clarify"):
            b = current_budget()
            if b is not None:
                data["usage"] = b.summary()
                self.cost_usd, self.tokens = b.cost_usd, b.tokens
        with self._lock:
            self.events.append(Event(len(self.events) + 1, type_, data))
            if type_ in TERMINAL:
                self.done = True
        if type_ in TERMINAL:
            _persist(self)

    def since(self, last_id: int) -> list[Event]:
        with self._lock:
            return self.events[last_id:]

    @property
    def status(self) -> str:
        if not self.done:
            return "running"
        return "error" if self.events and self.events[-1].type == "error" else "done"


_RUNS: dict[str, Run] = {}
MAX_RUNS = 500


def _persist(run: Run) -> None:
    if not run.workspace_id:  # ephemeral run (evals): nothing to scope it to
        return
    try:
        with session() as s:
            row = s.get(RunRow, run.id)
            if row is None:
                row = RunRow(id=run.id, workspace_id=run.workspace_id, dataset_id=run.dataset_id,
                             question=run.question[:600], created_at=now_iso(), kind=run.kind, request=run.request,
                             attempts=run.attempts)
                s.add(row)
            with run._lock:
                row.status = run.status
                row.events = [{"id": e.id, "type": e.type, "data": e.data} for e in run.events]
            row.candidates = run.candidates
            row.cost_usd, row.tokens = run.cost_usd, run.tokens
            row.kind, row.request, row.attempts = run.kind, run.request, run.attempts
            row.ambiguous_term = run.ambiguous_term
    except Exception:  # persistence must never break a live run
        log.exception("could not persist run %s", run.id)


def create(workspace_id: str, dataset_id: str, question: str, kind: str = "ask",
           request: dict[str, Any] | None = None) -> Run:
    if len(_RUNS) >= MAX_RUNS:  # evict finished runs first; a live run is never dropped from memory
        for k in sorted((k for k in _RUNS if _RUNS[k].done), key=lambda k: _RUNS[k].created)[: MAX_RUNS // 5]:
            _RUNS.pop(k, None)
    run = Run(id=uuid.uuid4().hex[:12], dataset_id=dataset_id, question=question, workspace_id=workspace_id,
              kind=kind, request=request)
    _RUNS[run.id] = run
    _persist(run)
    return run


def _from_row(row: RunRow) -> Run:
    return Run(id=row.id, dataset_id=row.dataset_id, question=row.question, workspace_id=row.workspace_id,
               events=[Event(e["id"], e["type"], e["data"]) for e in row.events],
               done=row.status != "running", candidates=list(row.candidates), ambiguous_term=row.ambiguous_term,
               kind=row.kind or "ask", request=row.request, attempts=row.attempts or 0,
               cost_usd=row.cost_usd or 0.0, tokens=row.tokens or 0)


def _resumable(run: Run) -> bool:
    return run.request is not None and run.attempts < MAX_ATTEMPTS


def get(workspace_id: str, run_id: str) -> Run | None:
    run = _RUNS.get(run_id)
    if run is not None:
        return run if run.workspace_id == workspace_id else None
    with session() as s:
        row = s.scalar(sa.select(RunRow).where(RunRow.id == run_id, RunRow.workspace_id == workspace_id))
        if row is None:
            return None
        run = _from_row(row)
    if not run.done and not _resumable(run):  # was in flight when its process died and cannot be re-run
        run.emit("error", message=INTERRUPTED)
    _RUNS[run.id] = run  # a resumable run stays 'running': the sweeper re-runs it and the stream picks it up
    return run


# ----------------------------- bounded execution, heartbeat, claim -----------------------------
INTERRUPTED = "This run was interrupted by a restart. Ask again."
MAX_ATTEMPTS = 2
STALE_AFTER_S = 30
WORKER_ID = uuid.uuid4().hex[:12]  # this process
_POOL: ThreadPoolExecutor | None = None
_POOL_LOCK = threading.Lock()
_ACTIVE: dict[str, str] = {}  # run id -> workspace id, for runs executing in this process


class TooManyRuns(RuntimeError):
    pass


def _pool() -> ThreadPoolExecutor:
    global _POOL
    with _POOL_LOCK:
        if _POOL is None:
            _POOL = ThreadPoolExecutor(max_workers=max(1, settings.run_workers), thread_name_prefix="run")
        return _POOL


def check_capacity(workspace_id: str) -> None:
    with _POOL_LOCK:
        n = sum(1 for w in _ACTIVE.values() if w == workspace_id)
    if n >= settings.runs_per_workspace:
        raise TooManyRuns(f"you already have {n} questions running; wait for one to finish")


def _stamp(run_id: str, *, claim: bool = False) -> None:
    try:
        with session() as s:
            row = s.get(RunRow, run_id)
            if row is not None:
                row.worker_id, row.heartbeat_at = WORKER_ID, now_iso()
    except Exception:
        log.exception("could not stamp run %s", run_id)


def submit(run: Run, fn: Callable[..., None], *args: Any) -> None:
    """Run `fn(*args)` on the bounded pool, beating a heartbeat until it finishes."""
    with _POOL_LOCK:
        _ACTIVE[run.id] = run.workspace_id
    if run.workspace_id:
        _stamp(run.id)

    def done(_f) -> None:
        with _POOL_LOCK:
            _ACTIVE.pop(run.id, None)

    from ..obs import bind

    def job() -> None:
        with bind(run_id=run.id, workspace_id=run.workspace_id):
            fn(*args)

    _pool().submit(job).add_done_callback(done)


def heartbeat() -> None:
    with _POOL_LOCK:
        ids = list(_ACTIVE)
    if not ids:
        return
    with session() as s:
        for row in s.scalars(sa.select(RunRow).where(RunRow.id.in_(ids))):
            row.worker_id, row.heartbeat_at = WORKER_ID, now_iso()


_RESUMER: Callable[[Run], None] | None = None


def set_resumer(fn: Callable[[Run], None]) -> None:
    """Registered by agent/dispatch.py (it knows how to start an ask or why run); avoids an import cycle."""
    global _RESUMER
    _RESUMER = fn


def recover() -> int:
    """Claim runs whose owner stopped beating (a crash, a restart, a dead peer). Each is atomically claimed (so two
    processes cannot both take it), then re-run from its stored request, or failed if it cannot be re-run.
    Returns how many runs were handled."""
    cutoff = (datetime.now(UTC) - timedelta(seconds=STALE_AFTER_S)).isoformat(timespec="seconds")
    handled = 0
    with session() as s:
        ids = [r for r in s.scalars(sa.select(RunRow.id).where(
            RunRow.status == "running",
            sa.or_(RunRow.heartbeat_at.is_(None), RunRow.heartbeat_at < cutoff)))
               if r not in _ACTIVE]
    for rid in ids:
        with session() as s:  # compare-and-set: only one claimant wins
            claimed = s.execute(sa.update(RunRow).where(
                RunRow.id == rid, RunRow.status == "running",
                sa.or_(RunRow.heartbeat_at.is_(None), RunRow.heartbeat_at < cutoff),
            ).values(worker_id=WORKER_ID, heartbeat_at=now_iso(), attempts=RunRow.attempts + 1)).rowcount
        if claimed != 1:
            continue
        with session() as s:
            row = s.get(RunRow, rid)
            run = _RUNS.get(rid) or _from_row(row)
            run.attempts = row.attempts
        _RUNS[rid] = run
        handled += 1
        if run.request is not None and run.attempts <= MAX_ATTEMPTS and _RESUMER is not None:
            try:
                log.info("resuming run after its worker stopped", extra={"run_id": rid, "attempt": run.attempts})
                _RESUMER(run)
                continue
            except Exception:
                log.exception("could not resume run %s", rid)
        if not run.done:
            run.emit("error", message=INTERRUPTED)
    return handled


async def stream(run: Run, last_id: int = 0):
    """Yield events after `last_id` until the run completes."""
    while True:
        for ev in run.since(last_id):
            last_id = ev.id
            yield ev
        if run.done and not run.since(last_id):
            return
        await asyncio.sleep(0.05)
