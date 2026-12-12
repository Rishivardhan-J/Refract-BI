from contextlib import asynccontextmanager

import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .. import __version__, background, obs
from ..agent import dispatch, runs  # noqa: F401  (dispatch registers the run resumer)
from ..config import settings
from ..db import migrate
from ..db.engine import get_engine
from .auth import check_startup
from .dashboards import public
from .dashboards import router as dashboards_router
from .feedback import router as feedback_router
from .routes import router


@asynccontextmanager
async def lifespan(_: FastAPI):
    obs.setup_logging()
    obs.init_sentry()
    check_startup()  # refuses unauthenticated dev mode in production
    try:
        migrate.upgrade()
    except sa.exc.OperationalError as e:
        raise RuntimeError(
            f"Cannot use the database at {get_engine().url.render_as_string(hide_password=True)}: "
            f"{str(e.orig).splitlines()[0] if e.orig else e}\n"
            "Fix the connection (user/password/port; something else may own that port), start the bundled one with "
            "`docker compose up -d postgres`, or unset REFRACT_DATABASE_URL to use the zero-setup SQLite file."
        ) from e
    runs.recover()
    background.start()
    yield
    background.stop()


def create_app() -> FastAPI:
    app = FastAPI(title="Refract BI API", version=__version__, lifespan=lifespan)
    app.add_middleware(obs.RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "Retry-After"],
    )
    app.include_router(router, prefix="/api")
    app.include_router(dashboards_router, prefix="/api")
    app.include_router(feedback_router, prefix="/api")
    app.include_router(public, prefix="/api")
    return app


app = create_app()
__all__ = ["app"]
