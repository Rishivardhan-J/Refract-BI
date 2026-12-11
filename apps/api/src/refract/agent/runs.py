"""Run store with resumable event streams (ids are monotonically increasing).

Live runs stream from memory; every run is also written to the database when it is created and again when it ends,
so finished runs (and pending refraction choices) survive an API restart. Runs are scoped to a workspace.
P6: LangGraph Postgres checkpointer for mid-run resume."""
import asyncio
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa

from ..db import session
from ..db.engine import now_iso
from ..db.models import RunRow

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
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def emit(self, type_: str, **data: Any) -> None:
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
                             question=run.question[:600], created_at=now_iso())
                s.add(row)
            with run._lock:
                row.status = run.status
                row.events = [{"id": e.id, "type": e.type, "data": e.data} for e in run.events]
            row.candidates = run.candidates
            row.ambiguous_term = run.ambiguous_term
    except Exception:  # persistence must never break a live run
        log.exception("could not persist run %s", run.id)


def create(workspace_id: str, dataset_id: str, question: str) -> Run:
    if len(_RUNS) >= MAX_RUNS:
        for k in sorted(_RUNS, key=lambda k: _RUNS[k].created)[: MAX_RUNS // 5]:
            _RUNS.pop(k, None)
    run = Run(id=uuid.uuid4().hex[:12], dataset_id=dataset_id, question=question, workspace_id=workspace_id)
    _RUNS[run.id] = run
    _persist(run)
    return run


def get(workspace_id: str, run_id: str) -> Run | None:
    run = _RUNS.get(run_id)
    if run is not None:
        return run if run.workspace_id == workspace_id else None
    with session() as s:
        row = s.scalar(sa.select(RunRow).where(RunRow.id == run_id, RunRow.workspace_id == workspace_id))
        if row is None:
            return None
        run = Run(id=row.id, dataset_id=row.dataset_id, question=row.question, workspace_id=row.workspace_id,
                  events=[Event(e["id"], e["type"], e["data"]) for e in row.events],
                  done=row.status != "running", candidates=list(row.candidates),
                  ambiguous_term=row.ambiguous_term)
    if not run.done:  # was in flight when the process died and is not in memory
        run.emit("error", message="This run was interrupted by a restart. Ask again.")
    _RUNS[run.id] = run
    return run


def recover() -> int:
    """Startup: runs left 'running' by a previous process can never finish; mark them failed."""
    with session() as s:
        stale = s.scalars(sa.select(RunRow).where(RunRow.status == "running")).all()
        for row in stale:
            row.status = "error"
            row.events = [*row.events, {"id": len(row.events) + 1, "type": "error",
                                        "data": {"message": "This run was interrupted by a restart. Ask again."}}]
        return len(stale)


async def stream(run: Run, last_id: int = 0):
    """Yield events after `last_id` until the run completes."""
    while True:
        for ev in run.since(last_id):
            last_id = ev.id
            yield ev
        if run.done and not run.since(last_id):
            return
        await asyncio.sleep(0.05)
