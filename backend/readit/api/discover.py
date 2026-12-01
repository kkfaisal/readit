"""Discover feed API: browse new DS/AI/ML papers, add them to the library, manage sources."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import Text, cast, false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from readit.api.deps import ProfileDep, SessionDep, SettingsDep
from readit.api.papers import EnqueueDep, ImportResult, create_import
from readit.db.models import DiscoveredItem, DiscoveryRun, Paper, PaperStatus
from readit.services.discover.config import DiscoveryConfig, load_config, save_config
from readit.services.discover.http import FetchError, PoliteClient
from readit.services.discover.refresh import last_refresh
from readit.services.discover.sources import find_pdf_in_page
from readit.services.ingest.sources import SourceError

router = APIRouter(prefix="/discover", tags=["discover"])

RefreshTrigger = Callable[[], None]


def celery_refresh() -> None:
    from readit.worker.app import app

    app.send_task("readit.discover_refresh", kwargs={"force": True})


def get_refresh_trigger() -> RefreshTrigger:
    return celery_refresh


RefreshDep = Annotated[RefreshTrigger, Depends(get_refresh_trigger)]


class ItemOut(BaseModel):
    id: uuid.UUID
    kind: Literal["paper", "post"]
    title: str
    authors: list[str]
    orgs: list[str]
    abstract: str | None
    arxiv_id: str | None
    url: str | None
    has_pdf: bool
    sources: list[str]
    categories: list[str]
    upvotes: int | None
    published_at: datetime | None
    paper_id: uuid.UUID | None = None  # set when already in the library
    paper_status: str | None = None


class ListOut(BaseModel):
    items: list[ItemOut]
    total: int
    last_refresh: datetime | None
    organisations: list[str]


class RunOut(BaseModel):
    source: str
    ok: bool
    found: int
    new: int
    error: str | None
    finished_at: datetime | None


def _source_label(s: str) -> str:
    return s.removeprefix("feed:")


@router.get("", response_model=ListOut)
async def list_items(
    profile: ProfileDep,
    session: SessionDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    org: Annotated[str | None, Query(max_length=80)] = None,
    source: Annotated[Literal["arxiv", "openalex", "huggingface", "feeds"] | None, Query()] = None,
    kind: Literal["paper", "post"] | None = None,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
    sort: Literal["recent", "trending"] = "recent",
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ListOut:
    since = datetime.now(UTC) - timedelta(days=days)
    stmt = select(DiscoveredItem).where(
        DiscoveredItem.hidden.is_(False),
        or_(DiscoveredItem.published_at >= since, DiscoveredItem.published_at.is_(None)),
    )
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                DiscoveredItem.title.ilike(like),
                DiscoveredItem.abstract.ilike(like),
                cast(DiscoveredItem.authors, Text).ilike(like),
            )
        )
    if org:
        stmt = stmt.where(cast(DiscoveredItem.orgs, Text).ilike(f'%"{org}"%'))
    if source == "feeds":
        stmt = stmt.where(cast(DiscoveredItem.sources, Text).ilike('%"feed:%'))
    elif source:
        stmt = stmt.where(cast(DiscoveredItem.sources, Text).ilike(f'%"{source}"%'))
    if kind:
        stmt = stmt.where(DiscoveredItem.kind == kind)
    if sort == "trending":
        stmt = stmt.where(DiscoveredItem.upvotes.is_not(None)).order_by(
            DiscoveredItem.upvotes.desc(), DiscoveredItem.published_at.desc()
        )
    else:
        stmt = stmt.order_by(
            DiscoveredItem.published_at.desc().nulls_last(), DiscoveredItem.first_seen_at.desc()
        )

    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = list((await session.execute(stmt.limit(limit).offset(offset))).scalars())
    in_library = await _library_matches(session, profile.id, rows)
    config = await load_config(session)
    return ListOut(
        items=[_out(r, in_library.get(r.id)) for r in rows],
        total=total,
        last_refresh=await last_refresh(session),
        organisations=[o.name for o in config.organisations],
    )


def _out(r: DiscoveredItem, paper: Paper | None) -> ItemOut:
    return ItemOut(
        id=r.id, kind=r.kind, title=r.title, authors=r.authors or [], orgs=r.orgs or [],
        abstract=r.abstract, arxiv_id=r.arxiv_id, url=r.url, has_pdf=bool(r.pdf_url or r.arxiv_id),
        sources=[_source_label(s) for s in r.sources or []], categories=r.categories or [],
        upvotes=r.upvotes, published_at=r.published_at,
        paper_id=paper.id if paper else None, paper_status=paper.status if paper else None,
    )  # fmt: skip


async def _library_matches(
    session: AsyncSession, profile_id: uuid.UUID, rows: list[DiscoveredItem]
) -> dict[uuid.UUID, Paper]:
    arxiv = {r.arxiv_id: r.id for r in rows if r.arxiv_id}
    refs = {r.pdf_url: r.id for r in rows if r.pdf_url} | {r.url: r.id for r in rows if r.url}
    if not arxiv and not refs:
        return {}
    papers = (
        await session.execute(
            select(Paper).where(
                Paper.profile_id == profile_id,
                Paper.status != PaperStatus.FAILED,
                or_(
                    *[Paper.arxiv_id.like(f"{a}%") for a in arxiv],
                    Paper.source_ref.in_(list(refs)) if refs else false(),
                ),
            )
        )
    ).scalars()
    out: dict[uuid.UUID, Paper] = {}
    for p in papers:
        base = (p.arxiv_id or "").split("v")[0]
        item_id = arxiv.get(base) or refs.get(p.source_ref or "")
        if item_id:
            out[item_id] = p
    return out


@router.post("/{item_id}/import", response_model=ImportResult)
async def import_item(
    item_id: uuid.UUID, profile: ProfileDep, session: SessionDep, enqueue: EnqueueDep
) -> ImportResult:
    """Add a discovered paper to the library. For research posts, look for the paper's PDF first."""
    item = await session.get(DiscoveredItem, item_id)
    if item is None:
        raise HTTPException(404, "Not found.")
    source = f"arxiv:{item.arxiv_id}" if item.arxiv_id else item.pdf_url
    if not source and item.url:
        async with PoliteClient(timeout=20) as client:
            try:
                page = await client.get(item.url, check_robots=True)
            except FetchError as exc:
                raise HTTPException(502, str(exc)) from exc
        arxiv_id, pdf = find_pdf_in_page(page.text, str(page.url))
        item.arxiv_id = item.arxiv_id or arxiv_id
        item.pdf_url = pdf
        await session.commit()
        source = f"arxiv:{arxiv_id}" if arxiv_id else pdf
    if not source:
        raise HTTPException(
            422, "This post does not link to a paper PDF. Open it on the website instead."
        )
    try:
        return await create_import(session, profile.id, source, enqueue, title=item.title)
    except SourceError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/{item_id}/hide", status_code=204)
async def hide_item(item_id: uuid.UUID, session: SessionDep) -> None:
    item = await session.get(DiscoveredItem, item_id)
    if item is None:
        raise HTTPException(404, "Not found.")
    item.hidden = True
    await session.commit()


@router.post("/refresh", status_code=202)
async def refresh_now(trigger: RefreshDep, settings: SettingsDep) -> dict[str, str]:
    if not settings.discover_enabled:
        raise HTTPException(409, "The Discover feed is turned off (DISCOVER_ENABLED=false).")
    trigger()
    return {"status": "started"}


@router.get("/status", response_model=list[RunOut])
async def status(session: SessionDep) -> list[RunOut]:
    """The latest run of each currently configured source."""
    config = await load_config(session)
    names = {"arXiv", "OpenAlex", "Hugging Face"} | {f.name for f in config.feeds}
    latest = (
        select(DiscoveryRun.source, func.max(DiscoveryRun.id).label("id"))
        .group_by(DiscoveryRun.source)
        .subquery()
    )
    rows = (
        await session.execute(
            select(DiscoveryRun)
            .join(latest, DiscoveryRun.id == latest.c.id)
            .order_by(DiscoveryRun.id)
        )
    ).scalars()
    return [
        RunOut(
            source=r.source,
            ok=r.ok,
            found=r.found,
            new=r.new,
            error=r.error,
            finished_at=r.finished_at,
        )
        for r in rows
        if r.source in names
    ]


@router.get("/settings", response_model=DiscoveryConfig)
async def get_settings_(session: SessionDep) -> DiscoveryConfig:
    return await load_config(session)


@router.put("/settings", response_model=DiscoveryConfig)
async def put_settings(body: DiscoveryConfig, session: SessionDep) -> DiscoveryConfig:
    import re

    for feed in body.feeds:
        if not feed.url.startswith(("https://", "http://")):
            raise HTTPException(422, f"{feed.name}: the address must start with https://")
        if feed.link_pattern:
            try:
                re.compile(feed.link_pattern)
            except re.error as exc:
                raise HTTPException(
                    422, f"{feed.name}: the link pattern is not valid ({exc})."
                ) from exc
    return await save_config(session, body)
