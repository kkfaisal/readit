"""Test fixtures: SQLite database, fake AI provider, API client. No network needed."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from readit.api import deps
from readit.config import Settings, get_settings
from readit.db.models import Base, Profile
from readit.db.session import get_session
from readit.llm.backends import FakeBackend
from readit.llm.router import LLMRouter


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        READIT_DATA_DIR=str(tmp_path),
        readit_secret_key="test-secret",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        redis_url="redis://127.0.0.1:1/0",  # nothing listens here: health reports "down"
        ollama_base_url="http://127.0.0.1:1",
        grobid_url="http://grobid.test",
        default_model_popover="fake/echo",
        default_model_explain="fake/echo",
        default_model_chat="fake/echo",
        default_model_paper_card="fake/echo",
        default_model_vision="fake/echo",
        default_model_embed="fake/echo",
        openai_api_key="",
        anthropic_api_key="",
        deepseek_api_key="",
        monthly_budget_usd=None,
    )


@pytest.fixture(autouse=True)
def _patch_settings(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    monkeypatch.setattr("readit.security.crypto.get_settings", lambda: settings)
    monkeypatch.setattr("readit.config.get_settings", lambda: settings)


@pytest.fixture
async def session(settings: Settings) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(settings.database_url)

    @event.listens_for(engine.sync_engine, "connect")
    def _fk_on(dbapi_conn, _record):  # type: ignore[no-untyped-def]
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")  # ON DELETE CASCADE like Postgres
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        yield s
    await engine.dispose()


@pytest.fixture
async def profile(session: AsyncSession) -> Profile:
    return await deps.ensure_default_profile(session)


@pytest.fixture
def fake() -> FakeBackend:
    return FakeBackend()


@pytest.fixture
def router(session: AsyncSession, settings: Settings, fake: FakeBackend) -> LLMRouter:
    # Cloud providers go to the fake backend too, so tests never call the network.
    return LLMRouter(session, settings, backend=fake, fake_backend=fake, allow_fake=True)


@pytest.fixture
def enqueued() -> list[uuid.UUID]:
    """Paper IDs the API asked the worker to import (the worker does not run in API tests)."""
    return []


@pytest.fixture
async def client(
    session: AsyncSession, settings: Settings, router: LLMRouter, enqueued: list[uuid.UUID]
) -> AsyncIterator[httpx.AsyncClient]:
    from readit.api import papers
    from readit.main import create_app

    app = create_app()
    app.dependency_overrides[papers.get_enqueue] = lambda: enqueued.append

    async def _session() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[deps.get_router] = lambda: router
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
