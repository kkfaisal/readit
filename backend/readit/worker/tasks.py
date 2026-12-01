"""Celery tasks. Each task runs its own asyncio loop and database engine."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from readit.config import get_settings
from readit.events import RedisPublisher
from readit.llm.router import LLMRouter
from readit.services.ingest.pipeline import Ingest
from readit.worker.app import app


async def _ingest(paper_id: str) -> str:
    settings = get_settings()
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    publisher = RedisPublisher(settings.redis_url)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            router = LLMRouter(session, settings)
            paper = await Ingest(session, settings, router, publisher).run(uuid.UUID(paper_id))
            return paper.status if paper else "missing"
    finally:
        await publisher.close()
        await engine.dispose()


@app.task(name="readit.ingest_paper", acks_late=True)  # type: ignore[untyped-decorator]
def ingest_paper(paper_id: str) -> str:
    return asyncio.run(_ingest(paper_id))


# --------------------------------------------------------------------------- discover feed

LOCK_KEY = "readit:discover:lock"
LOCK_SECONDS = 30 * 60


async def _discover(force: bool) -> str:
    import redis.asyncio as redis

    from readit.services.discover.config import load_config
    from readit.services.discover.refresh import last_refresh, refresh

    settings = get_settings()
    if not settings.discover_enabled:
        return "disabled"
    lock = redis.from_url(settings.redis_url)
    if not await lock.set(LOCK_KEY, "1", nx=True, ex=LOCK_SECONDS):
        await lock.aclose()
        return "already running"
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            config = await load_config(session)
            last = await last_refresh(session)
            due = last is None or datetime.now(UTC) - last >= timedelta(hours=config.refresh_hours)
            if not (force or due):
                return "not due"
            runs = await refresh(session, settings, config)
            return ", ".join(f"{r.source}: {'+' + str(r.new) if r.ok else 'failed'}" for r in runs)
    finally:
        await lock.delete(LOCK_KEY)
        await lock.aclose()
        await engine.dispose()


@app.task(name="readit.discover_refresh")  # type: ignore[untyped-decorator]
def discover_refresh(force: bool = True) -> str:
    """Refresh the Discover feed now (button) or when due (hourly tick)."""
    return asyncio.run(_discover(force))
