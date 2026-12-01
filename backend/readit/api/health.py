"""GET /api/health: status of the app and the services it depends on."""

from __future__ import annotations

import asyncio
from typing import Literal

import httpx
from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import text

from readit import __version__
from readit.api.deps import SessionDep, SettingsDep, ensure_default_profile
from readit.llm.router import LLMRouter
from readit.llm.types import CallContext, Task

router = APIRouter(tags=["health"])

Status = Literal["ok", "down", "skipped"]


class Check(BaseModel):
    status: Status
    detail: str | None = None


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    mode: str
    offline_mode: bool
    checks: dict[str, Check]


async def _check_db(session: SessionDep) -> Check:
    try:
        await session.execute(text("SELECT 1"))
        return Check(status="ok")
    except Exception as exc:
        return Check(status="down", detail=type(exc).__name__)


async def _check_redis(url: str) -> Check:
    try:
        import redis.asyncio as redis

        client = redis.from_url(url, socket_connect_timeout=2, socket_timeout=2)
        try:
            await client.ping()
        finally:
            await client.aclose()
        return Check(status="ok")
    except Exception as exc:
        return Check(status="down", detail=type(exc).__name__)


async def _check_ollama(base_url: str) -> Check:
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            resp = await client.get(f"{base_url.rstrip('/')}/api/version")
            resp.raise_for_status()
            return Check(status="ok", detail=f"Ollama {resp.json().get('version', '?')}")
    except Exception:
        return Check(status="down", detail=f"Not reachable at {base_url}")


async def _ollama_in_use(session: SessionDep, settings: SettingsDep) -> bool:
    try:
        profile = await ensure_default_profile(session)
        router_ = LLMRouter(session, settings)
        ctx = CallContext(profile_id=profile.id)
        return any([(await router_.resolve(t, ctx)).provider == "ollama" for t in Task])
    except Exception:
        return True  # cannot tell: check it


async def _check_grobid(base_url: str, enabled: bool) -> Check:
    if not enabled:
        return Check(status="skipped", detail="Turned off: using the basic PDF reader")
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            resp = await client.get(f"{base_url.rstrip('/')}/api/isalive")
            resp.raise_for_status()
            return Check(status="ok")
    except Exception:
        return Check(status="down", detail="Not reachable: papers use the basic PDF reader")


@router.get("/health", response_model=Health)
async def health(session: SessionDep, settings: SettingsDep) -> Health:
    db = await _check_db(session)
    in_use = db.status == "ok" and await _ollama_in_use(session, settings)
    redis_check, ollama, grobid = await asyncio.gather(
        _check_redis(settings.redis_url),
        _check_ollama(settings.ollama_base_url),
        _check_grobid(settings.grobid_url, settings.grobid_enabled),
    )
    if not in_use and ollama.status != "ok":
        ollama = Check(status="skipped", detail="Not in use: every task uses a cloud provider")
    checks = {"database": db, "redis": redis_check, "grobid": grobid, "ollama": ollama}
    # Ollama is optional (cloud-only setups), so it does not make the app "degraded".
    core_ok = db.status == "ok" and redis_check.status == "ok"
    return Health(
        status="ok" if core_ok else "degraded",
        version=__version__,
        mode=settings.readit_mode,
        offline_mode=settings.offline_mode,
        checks=checks,
    )
