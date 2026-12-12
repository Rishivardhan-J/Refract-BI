"""Observability: structured logs carrying request/run/workspace ids, a request-id middleware, optional Sentry."""
import contextlib
import json
import logging
import os
import sys
import time
import uuid
from collections.abc import Iterator
from contextvars import ContextVar
from typing import Any

from .config import settings

_CTX: ContextVar[dict[str, str]] = ContextVar("refract_log_ctx", default={})  # noqa: B039
_STD = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime", "taskName"}


@contextlib.contextmanager
def bind(**kv: str) -> Iterator[None]:
    """Attach ids (request_id, run_id, workspace_id) to every log line emitted inside the block."""
    token = _CTX.set({**_CTX.get(), **{k: v for k, v in kv.items() if v}})
    try:
        yield
    finally:
        _CTX.reset(token)


def current() -> dict[str, str]:
    return dict(_CTX.get())


class _CtxFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        for k, v in _CTX.get().items():
            if not hasattr(record, k):
                setattr(record, k, v)
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {"ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"), "level": record.levelname,
                               "logger": record.name, "msg": record.getMessage()}
        for k, v in record.__dict__.items():
            if k not in _STD and not k.startswith("_"):
                out[k] = v
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


def setup_logging() -> None:
    root = logging.getLogger()
    if getattr(root, "_refract_configured", False):
        return
    h = logging.StreamHandler(sys.stderr)
    h.addFilter(_CtxFilter())
    if settings.log_format == "json":
        h.setFormatter(JsonFormatter())
    else:
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root.handlers = [h]
    root.setLevel(os.environ.get("REFRACT_LOG_LEVEL", "INFO"))
    root._refract_configured = True  # type: ignore[attr-defined]


def init_sentry() -> bool:
    """Optional: only when SENTRY_DSN is set and sentry-sdk is installed. Never sends request bodies."""
    dsn = os.environ.get("SENTRY_DSN", "")
    if not dsn:
        return False
    try:
        import sentry_sdk
    except ImportError:
        logging.getLogger(__name__).warning("SENTRY_DSN is set but sentry-sdk is not installed")
        return False
    sentry_sdk.init(dsn=dsn, send_default_pii=False, max_request_body_size="never",
                    traces_sample_rate=float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "0")),
                    environment=settings.env)
    return True


class RequestContextMiddleware:
    """Pure ASGI (no response buffering, so SSE streams are unaffected): request id in, `X-Request-ID` out, access log."""

    def __init__(self, app) -> None:
        self.app = app
        self.log = logging.getLogger("refract.access")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        rid = (headers.get(b"x-request-id", b"").decode("latin-1")[:64] or uuid.uuid4().hex[:16])
        rid = "".join(ch for ch in rid if ch.isalnum() or ch in "-_") or uuid.uuid4().hex[:16]
        status = {"code": 0}
        t0 = time.perf_counter()

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", rid.encode()))
            await send(message)

        with bind(request_id=rid):
            try:
                await self.app(scope, receive, send_wrapper)
            finally:
                if scope["path"] != "/api/health":
                    self.log.info("request", extra={"method": scope["method"], "path": scope["path"],
                                                    "status": status["code"],
                                                    "ms": int((time.perf_counter() - t0) * 1000)})
