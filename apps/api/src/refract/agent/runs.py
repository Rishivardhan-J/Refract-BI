"""In-memory run store with resumable event streams (ids are monotonically increasing).
P6: swap for Postgres-backed events + LangGraph checkpointer."""
import asyncio
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

TERMINAL = ("answer", "clarify", "refract", "error")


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

    def since(self, last_id: int) -> list[Event]:
        with self._lock:
            return self.events[last_id:]


_RUNS: dict[str, Run] = {}
MAX_RUNS = 500


def create(dataset_id: str, question: str) -> Run:
    if len(_RUNS) >= MAX_RUNS:
        for k in sorted(_RUNS, key=lambda k: _RUNS[k].created)[: MAX_RUNS // 5]:
            _RUNS.pop(k, None)
    run = Run(id=uuid.uuid4().hex[:12], dataset_id=dataset_id, question=question)
    _RUNS[run.id] = run
    return run


def get(run_id: str) -> Run | None:
    return _RUNS.get(run_id)


async def stream(run: Run, last_id: int = 0):
    """Yield events after `last_id` until the run completes."""
    while True:
        for ev in run.since(last_id):
            last_id = ev.id
            yield ev
        if run.done and not run.since(last_id):
            return
        await asyncio.sleep(0.05)
