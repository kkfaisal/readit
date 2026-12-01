"""Shared FastAPI dependencies."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from readit.config import Settings, get_settings
from readit.db.models import Profile
from readit.db.session import get_session
from readit.llm.router import LLMRouter

SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


async def ensure_default_profile(session: AsyncSession) -> Profile:
    """Single-user mode (ACC-1): make sure exactly one profile exists."""
    stmt = select(Profile).order_by(Profile.created_at, Profile.id).limit(1)
    profile = (await session.execute(stmt)).scalar_one_or_none()
    if profile is None:
        profile = Profile(name="Reader")
        session.add(profile)
        await session.commit()
    return profile


async def current_profile(session: SessionDep, settings: SettingsDep) -> Profile:
    if settings.readit_mode != "single":
        # Local profiles with login arrive in v1.1 (ACC-3).
        raise HTTPException(501, "Profiles mode is not available yet; use READIT_MODE=single.")
    return await ensure_default_profile(session)


ProfileDep = Annotated[Profile, Depends(current_profile)]


def get_router(session: SessionDep, settings: SettingsDep) -> LLMRouter:
    return LLMRouter(session, settings)


RouterDep = Annotated[LLMRouter, Depends(get_router)]
