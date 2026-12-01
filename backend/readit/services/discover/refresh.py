"""Refresh the Discover feed: fetch every enabled source, merge duplicates, prune old items."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from readit.config import Settings
from readit.db.models import DiscoveredItem, DiscoveryRun
from readit.services.discover import sources as src
from readit.services.discover.config import DiscoveryConfig, Feed, load_config
from readit.services.discover.http import PoliteClient

log = logging.getLogger("readit.discover")


def _merge_list(a: list[str], b: list[str]) -> list[str]:
    out = list(a)
    for x in b:
        if x and x not in out:
            out.append(x)
    return out


async def upsert(session: AsyncSession, found: list[src.Found]) -> int:
    """Insert new items and merge repeats (same arXiv ID, DOI or URL). Returns how many are new."""
    by_key: dict[str, src.Found] = {}
    now = datetime.now(UTC)
    for f in found:
        if f.published_at and f.published_at > now:
            f.published_at = now  # journal issue dates can lie in the future; don't sort them first
        if f.key in by_key:  # same paper twice in one batch (e.g. arXiv and Hugging Face)
            _merge_found(by_key[f.key], f)
        else:
            by_key[f.key] = f
    if not by_key:
        return 0
    existing = {
        row.key: row
        for row in (
            await session.execute(
                select(DiscoveredItem).where(DiscoveredItem.key.in_(list(by_key)))
            )
        ).scalars()
    }
    new = 0
    for key, f in by_key.items():
        row = existing.get(key)
        if row is None:
            session.add(
                DiscoveredItem(
                    key=key, kind=f.kind, title=f.title, authors=f.authors, orgs=f.orgs,
                    abstract=f.abstract, arxiv_id=f.arxiv_id, doi=f.doi, url=f.url,
                    pdf_url=f.pdf_url, categories=f.categories, sources=[f.source],
                    upvotes=f.upvotes, published_at=f.published_at,
                )
            )  # fmt: skip
            new += 1
            continue
        row.sources = _merge_list(row.sources or [], [f.source])
        row.orgs = _merge_list(row.orgs or [], f.orgs)
        row.categories = _merge_list(row.categories or [], f.categories)
        row.authors = row.authors or f.authors
        row.abstract = row.abstract or f.abstract
        row.doi = row.doi or f.doi
        row.pdf_url = row.pdf_url or f.pdf_url
        if f.kind == "paper":
            row.kind = "paper"
        if f.upvotes is not None:
            row.upvotes = max(row.upvotes or 0, f.upvotes)
        if f.published_at and (
            row.published_at is None or f.published_at < _aware(row.published_at)
        ):
            row.published_at = f.published_at
    await session.commit()
    return new


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _merge_found(a: src.Found, b: src.Found) -> None:
    a.orgs = _merge_list(a.orgs, b.orgs)
    a.categories = _merge_list(a.categories, b.categories)
    a.authors = a.authors or b.authors
    a.abstract = a.abstract or b.abstract
    a.pdf_url = a.pdf_url or b.pdf_url
    if b.upvotes is not None:
        a.upvotes = max(a.upvotes or 0, b.upvotes)


Fetcher = Callable[[PoliteClient], Awaitable[list[src.Found]]]


async def refresh(
    session: AsyncSession,
    settings: Settings,
    config: DiscoveryConfig | None = None,
    client: PoliteClient | None = None,
) -> list[DiscoveryRun]:
    """Run every enabled source once. One failing source never stops the others."""
    config = config or await load_config(session)
    known_urls = {
        src.canonical_url(u)
        for u in (
            await session.execute(select(DiscoveredItem.url).where(DiscoveredItem.url.is_not(None)))
        ).scalars()
        if u
    }

    async def arxiv(c: PoliteClient) -> list[src.Found]:
        return await src.fetch_arxiv(c, config)

    async def openalex(c: PoliteClient) -> list[src.Found]:
        return await src.fetch_openalex(c, config, settings.openalex_api_key)

    async def huggingface(c: PoliteClient) -> list[src.Found]:
        return await src.fetch_huggingface(c, config)

    def feed_job(feed: Feed) -> Fetcher:
        async def run(c: PoliteClient) -> list[src.Found]:
            return await src.fetch_feed(c, feed, config, known_urls)

        return run

    jobs: list[tuple[str, Fetcher]] = []
    if config.sources.arxiv:
        jobs.append(("arXiv", arxiv))
    if config.sources.openalex:
        jobs.append(("OpenAlex", openalex))
    if config.sources.huggingface:
        jobs.append(("Hugging Face", huggingface))
    if config.sources.feeds:
        jobs += [(f.name, feed_job(f)) for f in config.feeds if f.enabled]

    runs: list[DiscoveryRun] = []
    own_client = client is None
    client = client or PoliteClient()
    try:
        for name, fetch in jobs:
            run = DiscoveryRun(source=name, started_at=datetime.now(UTC))
            try:
                found = await fetch(client)
                run.found = len(found)
                run.new = await upsert(session, found)
                run.ok = True
            except Exception as exc:  # report and continue with the next source
                await session.rollback()
                run.error = str(exc)[:500] or type(exc).__name__
                log.warning("Discover source %s failed: %s", name, run.error)
            run.finished_at = datetime.now(UTC)
            session.add(run)
            await session.commit()
            runs.append(run)
    finally:
        if own_client:
            await client.__aexit__(None, None, None)

    await prune(session, config)
    return runs


async def prune(session: AsyncSession, config: DiscoveryConfig) -> None:
    cutoff = datetime.now(UTC) - timedelta(days=config.keep_days)
    await session.execute(delete(DiscoveredItem).where(DiscoveredItem.first_seen_at < cutoff))
    await session.execute(delete(DiscoveryRun).where(DiscoveryRun.started_at < cutoff))
    await session.commit()


async def last_refresh(session: AsyncSession) -> datetime | None:
    row = (
        await session.execute(
            select(DiscoveryRun.finished_at).order_by(DiscoveryRun.id.desc()).limit(1)
        )
    ).scalar_one_or_none()
    return _aware(row) if row else None
