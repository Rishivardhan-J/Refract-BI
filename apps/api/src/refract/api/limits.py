"""Rate limits and upload guards.

In-process sliding windows: right for the single always-on machine this app deploys to (see docs/SECURITY.md); a
multi-machine deployment would move the counters to Postgres/Redis. Disabled with REFRACT_RATE_LIMIT_ENABLED=false."""
import threading
import time
from collections import defaultdict, deque

from fastapi import Depends, HTTPException, Request, UploadFile

from ..config import settings
from .auth import Principal, principal

# class -> [(window seconds, max requests)]
LIMITS: dict[str, list[tuple[int, int]]] = {
    "llm": [(60, 20), (86_400, 300)],  # ask, why, choose, edit, clean/plan: these can cost money
    "upload": [(3_600, 10)],
    "feedback": [(60, 30)],
    "share": [(60, 60)],  # public share endpoints, per client IP
    "share_token": [(60, 300)],  # ... and per link
    "default": [(60, 600)],
}

_HITS: dict[str, deque[float]] = defaultdict(deque)
_LOCK = threading.Lock()


def reset() -> None:
    with _LOCK:
        _HITS.clear()


def check(key: str, klass: str) -> None:
    """Count one hit; raise 429 (with Retry-After) when any window of the class is full."""
    if not settings.rate_limit_enabled:
        return
    now = time.monotonic()
    with _LOCK:
        for window, maximum in LIMITS[klass]:
            scale = settings.rate_limit_scale
            dq = _HITS[f"{klass}:{window}:{key}"]
            while dq and dq[0] <= now - window:
                dq.popleft()
            if len(dq) >= max(1, int(maximum * scale)):
                retry = max(1, int(window - (now - dq[0])) + 1)
                raise HTTPException(status_code=429, detail=f"too many requests; try again in {retry}s",
                                    headers={"Retry-After": str(retry)})
        for window, _ in LIMITS[klass]:
            _HITS[f"{klass}:{window}:{key}"].append(now)
        if len(_HITS) > 20_000:  # bound memory: drop idle keys
            for k in [k for k, v in _HITS.items() if not v or v[-1] < now - 86_400]:
                _HITS.pop(k, None)


def client_ip(request: Request) -> str:
    if settings.trust_proxy:
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def limited(klass: str):
    """Dependency for authenticated routes: counts against the signed-in user. Returns the principal."""
    def dep(p: Principal = Depends(principal)) -> Principal:
        check(p.user_id, klass)
        return p
    return dep


def public_limited(request: Request) -> None:
    check(client_ip(request), "share")


async def read_upload(file: UploadFile) -> bytes:
    """Read an upload with a hard size cap, stopping as soon as it is exceeded (never buffers an oversize body)."""
    cap = settings.max_upload_mb * 1024 * 1024
    from ..data.ingest import IngestError

    chunks: list[bytes] = []
    size = 0
    while chunk := await file.read(1024 * 1024):
        size += len(chunk)
        if size > cap:
            raise IngestError(f"file is larger than the {settings.max_upload_mb} MB limit")
        chunks.append(chunk)
    return b"".join(chunks)


# Predefined dependencies (FastAPI style: a module-level object, not a call in the signature).
LLM = Depends(limited("llm"))
UPLOAD = Depends(limited("upload"))
FEEDBACK = Depends(limited("feedback"))
DEFAULT = Depends(limited("default"))
