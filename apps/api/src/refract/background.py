"""One daemon thread per API process: run heartbeats, claiming runs whose owner died, and the periodic data sweep."""
import logging
import threading
import time

from .agent import dispatch, runs  # noqa: F401  (dispatch registers the run resumer)
from .config import settings

log = logging.getLogger(__name__)
_STOP = threading.Event()
_THREAD: threading.Thread | None = None
BEAT_S = 10
CLAIM_S = 15


def _loop() -> None:
    from .data import lifecycle

    last_claim = last_sweep = 0.0
    while not _STOP.wait(BEAT_S):
        now = time.monotonic()
        try:
            runs.heartbeat()
            if now - last_claim >= CLAIM_S:
                last_claim = now
                runs.recover()
            if settings.maintenance_interval_min > 0 and now - last_sweep >= settings.maintenance_interval_min * 60:
                last_sweep = now
                lifecycle.sweep()
        except Exception:
            log.exception("background task failed")


def start() -> None:
    global _THREAD
    if _THREAD is not None and _THREAD.is_alive():
        return
    _STOP.clear()
    _THREAD = threading.Thread(target=_loop, name="refract-background", daemon=True)
    _THREAD.start()


def stop() -> None:
    _STOP.set()
