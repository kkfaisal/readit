"""Papers API: upload, import, library list, structure and live progress (6.1, 6.2)."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import Text, cast, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from readit.api.deps import ProfileDep, SessionDep, SettingsDep
from readit.config import Settings
from readit.db.models import Chunk, Paper, PaperStatus, QANode, Section
from readit.events import subscribe
from readit.services.ingest import sources, storage

router = APIRouter(prefix="/papers", tags=["papers"])
events_router = APIRouter(tags=["events"])

Enqueue = Callable[[uuid.UUID], None]
STALE_AFTER = timedelta(minutes=15)


def celery_enqueue(paper_id: uuid.UUID) -> None:
    from readit.worker.app import app

    app.send_task("readit.ingest_paper", args=[str(paper_id)])


def get_enqueue() -> Enqueue:
    return celery_enqueue


EnqueueDep = Annotated[Enqueue, Depends(get_enqueue)]


# --------------------------------------------------------------------------- schemas


class PaperOut(BaseModel):
    id: uuid.UUID
    title: str | None
    authors: list[str]
    abstract: str | None
    year: int | None
    venue: str | None
    doi: str | None
    arxiv_id: str | None
    source: str
    status: str
    error: str | None
    warnings: list[str]
    page_count: int | None
    parser: str | None
    in_scope: bool | None
    domain_reason: str | None
    local_only: bool
    reading_status: Literal["to_read", "reading", "done"]
    tags: list[str]
    question_count: int = 0
    created_at: datetime
    updated_at: datetime


class UploadResult(BaseModel):
    filename: str
    paper: PaperOut | None = None
    duplicate: bool = False
    error: str | None = None


class ImportIn(BaseModel):
    source: str = Field(min_length=1, max_length=500)


class ImportResult(BaseModel):
    paper: PaperOut
    duplicate: bool = False


class PaperPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    tags: list[Annotated[str, Field(min_length=1, max_length=40)]] | None = Field(
        default=None, max_length=30
    )
    reading_status: Literal["to_read", "reading", "done"] | None = None
    local_only: bool | None = None


class ChunkOut(BaseModel):
    id: uuid.UUID
    ordinal: int
    kind: str
    text: str
    page: int | None
    bbox: list[float] | None


class SectionOut(BaseModel):
    id: uuid.UUID
    heading: str
    level: int
    page_start: int | None
    page_end: int | None
    chunks: list[ChunkOut]


class StructureOut(BaseModel):
    paper_id: uuid.UUID
    parser: str | None
    sections: list[SectionOut]


def to_out(p: Paper, question_count: int = 0) -> PaperOut:
    warnings = (p.progress or {}).get("warnings") or []
    return PaperOut(
        id=p.id,
        title=p.title,
        authors=p.authors or [],
        abstract=p.abstract,
        year=p.year,
        venue=p.venue,
        doi=p.doi,
        arxiv_id=p.arxiv_id,
        source=p.source,
        status=p.status,
        error=p.error,
        warnings=[str(w) for w in warnings] if isinstance(warnings, list) else [],
        page_count=p.page_count,
        parser=p.parser,
        in_scope=p.in_scope,
        domain_reason=p.domain_reason,
        local_only=p.local_only,
        reading_status=p.reading_status,
        tags=p.tags or [],
        question_count=question_count,
        created_at=p.created_at,
        updated_at=p.updated_at,
    )


async def _get_paper(session: AsyncSession, profile_id: uuid.UUID, paper_id: uuid.UUID) -> Paper:
    paper = await session.get(Paper, paper_id)
    if paper is None or paper.profile_id != profile_id:
        raise HTTPException(404, "Paper not found.")
    return paper


# --------------------------------------------------------------------------- create


async def _read_limited(file: UploadFile, settings: Settings) -> bytes:
    limit = settings.max_upload_mb * 1_000_000
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise storage.PdfError(f"The file is larger than {settings.max_upload_mb} MB.")
    return data


@router.post("", response_model=list[UploadResult])
async def upload_papers(
    profile: ProfileDep,
    session: SessionDep,
    settings: SettingsDep,
    enqueue: EnqueueDep,
    files: Annotated[list[UploadFile], File(description="One or more PDF files")],
) -> list[UploadResult]:
    """Upload PDFs (ING-1). Each file is checked on its own; one bad file does not stop others."""
    if len(files) > 50:
        raise HTTPException(413, "Upload at most 50 files at a time.")
    results: list[UploadResult] = []
    for file in files:
        name = (file.filename or "paper.pdf")[:200]
        try:
            data = await _read_limited(file, settings)
            pages = await asyncio.to_thread(storage.validate_pdf, data, settings)
        except storage.PdfError as exc:
            results.append(UploadResult(filename=name, error=str(exc)))
            continue
        digest = storage.sha256(data)
        existing = (
            await session.execute(
                select(Paper).where(Paper.profile_id == profile.id, Paper.sha256 == digest)
            )
        ).scalar_one_or_none()
        if existing:
            results.append(UploadResult(filename=name, paper=to_out(existing), duplicate=True))
            continue
        digest, path = await asyncio.to_thread(storage.store_pdf, data, profile.id, settings)
        title = name.removesuffix(".pdf").removesuffix(".PDF").replace("_", " ").strip()
        paper = Paper(
            profile_id=profile.id,
            title=title or None,
            source="upload",
            source_ref=name,
            sha256=digest,
            pdf_path=str(path),
            page_count=pages,
            status=PaperStatus.QUEUED,
        )
        session.add(paper)
        await session.commit()
        enqueue(paper.id)
        results.append(UploadResult(filename=name, paper=to_out(paper)))
    return results


@router.post("/import", response_model=ImportResult)
async def import_paper(
    body: ImportIn, profile: ProfileDep, session: SessionDep, enqueue: EnqueueDep
) -> ImportResult:
    """Import by arXiv ID/URL, DOI or PDF link (ING-2). Downloading happens in the worker."""
    try:
        return await create_import(session, profile.id, body.source, enqueue)
    except sources.SourceError as exc:
        raise HTTPException(422, str(exc)) from exc


async def create_import(
    session: AsyncSession,
    profile_id: uuid.UUID,
    source_text: str,
    enqueue: Enqueue,
    title: str | None = None,
) -> ImportResult:
    """Create (or find) a paper to import. Used by the import box and the Discover feed."""
    src = sources.parse_source(source_text)
    if src.kind in ("arxiv", "doi"):
        if src.kind == "arxiv":
            base_id = src.ref.split("v")[0]  # same paper, any version
            match = or_(Paper.arxiv_id == base_id, Paper.arxiv_id.like(f"{base_id}v%"))
        else:
            match = func.lower(Paper.doi) == src.ref.lower()
        existing = (
            (
                await session.execute(
                    select(Paper).where(
                        Paper.profile_id == profile_id, match, Paper.status != PaperStatus.FAILED
                    )
                )
            )
            .scalars()
            .first()
        )
        if existing:
            return ImportResult(paper=to_out(existing), duplicate=True)
    else:
        existing = (
            (
                await session.execute(
                    select(Paper).where(
                        Paper.profile_id == profile_id,
                        Paper.source_ref == src.ref,
                        Paper.status != PaperStatus.FAILED,
                    )
                )
            )
            .scalars()
            .first()
        )
        if existing:
            return ImportResult(paper=to_out(existing), duplicate=True)

    paper = Paper(
        profile_id=profile_id,
        title=title or (f"arXiv {src.ref}" if src.kind == "arxiv" else None),
        arxiv_id=src.ref if src.kind == "arxiv" else None,
        doi=src.ref if src.kind == "doi" else None,
        source=src.kind,
        source_ref=src.ref,
        status=PaperStatus.QUEUED,
    )
    session.add(paper)
    await session.commit()
    enqueue(paper.id)
    return ImportResult(paper=to_out(paper))


# --------------------------------------------------------------------------- read


SortKey = Literal["recent", "title", "year"]


@router.get("", response_model=list[PaperOut])
async def list_papers(
    profile: ProfileDep,
    session: SessionDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    status: Annotated[str | None, Query(description="ready, failed, active, or a status")] = None,
    reading_status: Literal["to_read", "reading", "done"] | None = None,
    tag: Annotated[str | None, Query(max_length=40)] = None,
    year: int | None = None,
    in_scope: bool | None = None,
    sort: SortKey = "recent",
) -> list[PaperOut]:
    """Library list with search and filters (LIB-1..3). Libraries are small, so no paging yet."""
    stmt = select(Paper).where(Paper.profile_id == profile.id)
    if status == "active":
        stmt = stmt.where(Paper.status.in_(PaperStatus.ACTIVE))
    elif status:
        stmt = stmt.where(Paper.status == status)
    if reading_status:
        stmt = stmt.where(Paper.reading_status == reading_status)
    if year:
        stmt = stmt.where(Paper.year == year)
    if in_scope is not None:
        stmt = stmt.where(Paper.in_scope.is_(in_scope))
    if q and q.strip():
        term = q.strip()
        like = f"%{term}%"
        meta_match = or_(
            Paper.title.ilike(like),
            Paper.abstract.ilike(like),
            cast(Paper.authors, Text).ilike(like),
        )
        if session.get_bind().dialect.name == "postgresql":
            text_match = (
                select(Chunk.id)
                .where(
                    Chunk.paper_id == Paper.id,
                    text("chunk.tsv @@ websearch_to_tsquery('english', :term)"),
                )
                .exists()
            )
        else:
            text_match = (
                select(Chunk.id).where(Chunk.paper_id == Paper.id, Chunk.text.ilike(like)).exists()
            )
        stmt = stmt.where(or_(meta_match, text_match)).params(term=term)
    order = {
        "recent": Paper.created_at.desc(),
        "title": func.lower(Paper.title).asc(),
        "year": Paper.year.desc().nulls_last(),
    }[sort]
    papers = (await session.execute(stmt.order_by(order))).scalars().all()
    if tag:
        papers = [p for p in papers if tag.lower() in (t.lower() for t in (p.tags or []))]
    counts = await _question_counts(session, profile.id)
    return [to_out(p, counts.get(p.id, 0)) for p in papers]


async def _question_counts(
    session: AsyncSession, profile_id: uuid.UUID, paper_id: uuid.UUID | None = None
) -> dict[uuid.UUID, int]:
    stmt = (
        select(QANode.paper_id, func.count())
        .where(QANode.profile_id == profile_id)
        .group_by(QANode.paper_id)
    )
    if paper_id is not None:
        stmt = stmt.where(QANode.paper_id == paper_id)
    return {pid: n for pid, n in (await session.execute(stmt)).all()}


@router.get("/{paper_id}", response_model=PaperOut)
async def get_paper(paper_id: uuid.UUID, profile: ProfileDep, session: SessionDep) -> PaperOut:
    paper = await _get_paper(session, profile.id, paper_id)
    counts = await _question_counts(session, profile.id, paper.id)
    return to_out(paper, counts.get(paper.id, 0))


@router.get("/{paper_id}/pdf")
async def get_pdf(paper_id: uuid.UUID, profile: ProfileDep, session: SessionDep) -> FileResponse:
    paper = await _get_paper(session, profile.id, paper_id)
    if not paper.pdf_path:
        raise HTTPException(404, "The PDF has not been downloaded yet.")
    filename = (paper.title or "paper")[:80].replace('"', "").replace("/", "-") + ".pdf"
    return FileResponse(
        paper.pdf_path,
        media_type="application/pdf",
        filename=filename,
        content_disposition_type="inline",
    )


@router.get("/{paper_id}/structure", response_model=StructureOut)
async def get_structure(
    paper_id: uuid.UUID, profile: ProfileDep, session: SessionDep
) -> StructureOut:
    paper = await _get_paper(session, profile.id, paper_id)
    sections = (
        (
            await session.execute(
                select(Section).where(Section.paper_id == paper.id).order_by(Section.ordinal)
            )
        )
        .scalars()
        .all()
    )
    chunks = (
        (
            await session.execute(
                select(Chunk).where(Chunk.paper_id == paper.id).order_by(Chunk.ordinal)
            )
        )
        .scalars()
        .all()
    )
    by_section: dict[uuid.UUID | None, list[ChunkOut]] = {}
    for c in chunks:
        by_section.setdefault(c.section_id, []).append(
            ChunkOut(id=c.id, ordinal=c.ordinal, kind=c.kind, text=c.text, page=c.page, bbox=c.bbox)
        )
    return StructureOut(
        paper_id=paper.id,
        parser=paper.parser,
        sections=[
            SectionOut(
                id=s.id,
                heading=s.heading,
                level=s.level,
                page_start=s.page_start,
                page_end=s.page_end,
                chunks=by_section.get(s.id, []),
            )  # fmt: skip
            for s in sections
        ],
    )


# --------------------------------------------------------------------------- update


@router.patch("/{paper_id}", response_model=PaperOut)
async def update_paper(
    paper_id: uuid.UUID, body: PaperPatch, profile: ProfileDep, session: SessionDep
) -> PaperOut:
    paper = await _get_paper(session, profile.id, paper_id)
    data = body.model_dump(exclude_none=True)
    if "tags" in data:
        seen: dict[str, str] = {}
        for t in data["tags"]:
            seen.setdefault(t.strip().lower(), t.strip())
        data["tags"] = [t for t in seen.values() if t]
    for field, value in data.items():
        setattr(paper, field, value)
    await session.commit()
    return to_out(paper)


@router.post("/{paper_id}/retry", response_model=PaperOut)
async def retry_paper(
    paper_id: uuid.UUID, profile: ProfileDep, session: SessionDep, enqueue: EnqueueDep
) -> PaperOut:
    paper = await _get_paper(session, profile.id, paper_id)
    updated = paper.updated_at if paper.updated_at.tzinfo else paper.updated_at.replace(tzinfo=UTC)
    stale = paper.status in PaperStatus.ACTIVE and datetime.now(UTC) - updated > STALE_AFTER
    if paper.status in PaperStatus.ACTIVE and not stale:
        raise HTTPException(409, "This paper is still being imported.")
    paper.status, paper.error = PaperStatus.QUEUED, None
    await session.commit()
    enqueue(paper.id)
    return to_out(paper)


@router.delete("/{paper_id}", status_code=204)
async def delete_paper(
    paper_id: uuid.UUID, profile: ProfileDep, session: SessionDep, settings: SettingsDep
) -> None:
    paper = await _get_paper(session, profile.id, paper_id)
    path = paper.pdf_path
    await session.delete(paper)
    await session.commit()
    await asyncio.to_thread(storage.delete_pdf, path, settings)


# --------------------------------------------------------------------------- events


@events_router.get("/events")
async def events(request: Request, profile: ProfileDep, settings: SettingsDep) -> StreamingResponse:
    """Server-Sent Events: import progress for this profile (ING-5)."""

    async def stream() -> AsyncIterator[str]:
        yield "retry: 3000\n\n"
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

        async def pump() -> None:
            async for event in subscribe(settings.redis_url, profile.id):
                await queue.put(event)

        task = asyncio.create_task(pump())
        try:
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                yield f"event: {event.get('type', 'message')}\ndata: {json.dumps(event)}\n\n"
        finally:
            task.cancel()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
