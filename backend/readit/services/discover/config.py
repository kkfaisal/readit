"""Discover feed settings: which sources, organisations and feeds to follow.

Stored as JSON in `app_setting` under the key "discovery" and editable in the UI.
"""

from __future__ import annotations

import copy
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from readit.db.models import AppSetting

KEY = "discovery"


class Organisation(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    openalex_ids: list[str] = Field(default_factory=list, max_length=20)  # e.g. "I4210127875"


class Feed(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    org: str | None = Field(default=None, max_length=80)
    url: str = Field(min_length=8, max_length=500)
    kind: Literal["rss", "page"] = "rss"
    # For kind "page": regex for article paths on the listing page, e.g. "^/research/[a-z0-9-]+$"
    link_pattern: str | None = Field(default=None, max_length=200)
    enabled: bool = True


class Sources(BaseModel):
    arxiv: bool = True
    openalex: bool = True
    huggingface: bool = True
    feeds: bool = True


class DiscoveryConfig(BaseModel):
    sources: Sources = Field(default_factory=Sources)
    arxiv_categories: list[str] = Field(
        default_factory=lambda: ["cs.LG", "cs.AI", "cs.CL", "cs.CV", "stat.ML"], max_length=20
    )
    arxiv_max_results: int = Field(default=200, ge=10, le=500)
    organisations: list[Organisation] = Field(default_factory=list, max_length=50)
    feeds: list[Feed] = Field(default_factory=list, max_length=50)
    days_back: int = Field(default=14, ge=1, le=90)  # how far back each refresh looks
    keep_days: int = Field(default=45, ge=7, le=365)  # discovered items older than this are pruned
    refresh_hours: int = Field(default=6, ge=1, le=168)


DEFAULT = DiscoveryConfig(
    organisations=[
        Organisation(name="Google", openalex_ids=["I1291425158"]),
        Organisation(name="Google DeepMind", openalex_ids=["I4210090411"]),
        Organisation(name="NVIDIA", openalex_ids=["I4210127875"]),
        Organisation(name="Anthropic", openalex_ids=["I4387930290"]),
        Organisation(name="OpenAI", openalex_ids=["I4210161460"]),
        Organisation(name="Meta", openalex_ids=["I4210114444"]),
        Organisation(name="Microsoft", openalex_ids=["I1290206253", "I4210113369", "I4210164937"]),
        Organisation(name="Apple", openalex_ids=["I4210153776"]),
    ],
    feeds=[
        Feed(name="Google Research blog", org="Google", url="https://research.google/blog/rss/"),
        Feed(
            name="Google DeepMind blog",
            org="Google DeepMind",
            url="https://deepmind.google/blog/rss.xml",
        ),
        Feed(name="NVIDIA Research", org="NVIDIA", url="https://research.nvidia.com/rss.xml"),
        Feed(
            name="Microsoft Research",
            org="Microsoft",
            url="https://www.microsoft.com/en-us/research/feed/",
        ),
        # OpenAI's robots.txt disallows automated reading of its news feed; its papers still
        # arrive through OpenAlex (organisation) and arXiv.
        Feed(
            name="Apple Machine Learning Research",
            org="Apple",
            url="https://machinelearning.apple.com/rss.xml",
        ),
        Feed(
            name="Anthropic research",
            org="Anthropic",
            url="https://www.anthropic.com/research",
            kind="page",
            link_pattern=r"^/research/[a-z0-9-]+$",
        ),
    ],
)


async def load_config(session: AsyncSession) -> DiscoveryConfig:
    row = await session.get(AppSetting, KEY)
    if row is None or not row.value:
        return copy.deepcopy(DEFAULT)
    return DiscoveryConfig.model_validate(row.value)


async def save_config(session: AsyncSession, config: DiscoveryConfig) -> DiscoveryConfig:
    row = await session.get(AppSetting, KEY)
    value: dict[str, Any] = config.model_dump(mode="json")
    if row is None:
        session.add(AppSetting(key=KEY, value=value))
    else:
        row.value = value
    await session.commit()
    return config
