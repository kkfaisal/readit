"""FastAPI application factory."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from readit import __version__
from readit.api import discover, health, papers, reader, settings
from readit.api.deps import ensure_default_profile
from readit.config import get_settings
from readit.db.session import init_engine, sessionmaker

log = logging.getLogger("readit")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    init_engine(get_settings().database_url)
    try:
        async with sessionmaker()() as session:
            await ensure_default_profile(session)
    except Exception:
        # The app still starts so /api/health can report what is wrong.
        log.exception("Could not prepare the default profile (is the database migrated?)")
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="readIT API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.include_router(health.router, prefix="/api")
    app.include_router(settings.router, prefix="/api")
    app.include_router(settings.profile_router, prefix="/api")
    app.include_router(papers.router, prefix="/api")
    app.include_router(papers.events_router, prefix="/api")
    app.include_router(reader.router, prefix="/api")
    app.include_router(discover.router, prefix="/api")
    return app


app = create_app()
