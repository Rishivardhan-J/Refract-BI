"""Engine + session helpers. Engines are cached per URL so tests can point `settings.database_url` elsewhere."""
import hashlib
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from ..config import settings
from .models import Workspace

_ENGINES: dict[str, sa.Engine] = {}
_LOCK = threading.Lock()


def normalize_url(url: str) -> str:
    """`postgresql://` -> the psycopg3 driver; everything else untouched."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def is_sqlite(engine: sa.Engine | None = None) -> bool:
    return (engine or get_engine()).dialect.name == "sqlite"


def _dumps(o: object) -> str:
    """Run events carry result rows, which hold dates and decimals; store them the way the SSE stream sends them."""
    return json.dumps(o, default=str)


def get_engine() -> sa.Engine:
    url = normalize_url(settings.database_url)
    with _LOCK:
        eng = _ENGINES.get(url)
        if eng is None:
            if url.startswith("sqlite"):
                path = sa.engine.make_url(url).database
                if path and path != ":memory:":
                    from pathlib import Path
                    Path(path).expanduser().parent.mkdir(parents=True, exist_ok=True)
                eng = sa.create_engine(url, connect_args={"check_same_thread": False, "timeout": 30}, json_serializer=_dumps)

                @sa.event.listens_for(eng, "connect")
                def _pragmas(conn, _):
                    cur = conn.cursor()
                    cur.execute("PRAGMA foreign_keys=ON")
                    cur.execute("PRAGMA journal_mode=WAL")
                    cur.close()
            else:
                eng = sa.create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=10, json_serializer=_dumps)
            _ENGINES[url] = eng
        return eng


def reset_engines() -> None:
    with _LOCK:
        for e in _ENGINES.values():
            e.dispose()
        _ENGINES.clear()


@contextmanager
def session() -> Iterator[Session]:
    """One unit of work: commit on success, roll back on error."""
    s = Session(get_engine(), expire_on_commit=False)
    try:
        yield s
        s.commit()
    except BaseException:
        s.rollback()
        raise
    finally:
        s.close()


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def ensure_workspace(ws: str, owner: str | None = None) -> None:
    with session() as s:
        if s.get(Workspace, ws) is None:
            s.add(Workspace(id=ws, owner_user_id=owner or ws, created_at=now_iso()))
            try:
                s.flush()
            except sa.exc.IntegrityError:  # lost a race with another request creating the same workspace
                s.rollback()


@contextmanager
def advisory_lock(key: str) -> Iterator[None]:
    """Cross-process mutex for one dataset (Postgres advisory lock). SQLite is single-writer, so a no-op there;
    callers also hold an in-process lock."""
    eng = get_engine()
    if is_sqlite(eng):
        yield
        return
    n = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)
    with eng.connect() as conn:
        conn.execute(sa.text("SELECT pg_advisory_lock(:k)"), {"k": n})
        try:
            yield
        finally:
            conn.execute(sa.text("SELECT pg_advisory_unlock(:k)"), {"k": n})
            conn.commit()
