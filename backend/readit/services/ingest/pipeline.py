"""The import pipeline run by the worker for each paper (TECHNICAL_DESIGN.md §5).

fetch → parse → chunk → embed → domain check → ready

Each step updates the paper status and the job row and publishes a progress
event. Steps are idempotent, so "Retry" simply runs the pipeline again.
Embedding and the domain check never fail the import: problems become warnings.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from readit.config import Settings
from readit.db.models import Chunk, ChunkEmbedding, Job, Paper, PaperStatus, Section
from readit.events import Publisher
from readit.llm.router import LLMRouter
from readit.llm.types import CallContext, LLMError
from readit.parsers.base import ParsedDoc
from readit.parsers.grobid import GrobidError, parse_with_grobid
from readit.parsers.pdfium import parse_with_pdfium
from readit.services.ingest import sources, storage
from readit.services.ingest.chunking import chunk_document
from readit.services.ingest.domain import check_domain
from readit.services.ingest.embeddings import embed_chunks

log = logging.getLogger("readit.ingest")

# GROBID output is used if it found at least this share of the text pdfium found.
GROBID_MIN_COVERAGE = 0.4


class IngestError(Exception):
    """A step failed in a way the user can understand. The message is shown in the Library."""


class Ingest:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        router: LLMRouter,
        publisher: Publisher,
    ):
        self.session = session
        self.settings = settings
        self.router = router
        self.publisher = publisher

    async def _update(self, paper: Paper, job: Job, status: str, pct: int, **extra: Any) -> None:
        paper.status = status
        job.step, job.pct = status, pct
        await self.session.commit()
        await self.publisher.publish(
            paper.profile_id,
            {
                "type": "paper",
                "paper_id": str(paper.id),
                "status": status,
                "pct": pct,
                "title": paper.title,
                **extra,
            },
        )

    # ------------------------------------------------------------------ steps

    async def _fetch(self, paper: Paper) -> bytes:
        if paper.pdf_path:
            path = Path(paper.pdf_path)
            if not await asyncio.to_thread(path.exists):
                raise IngestError("The stored PDF is missing. Delete this paper and upload again.")
            return await asyncio.to_thread(path.read_bytes)

        max_bytes = self.settings.max_upload_mb * 1_000_000
        ref = paper.source_ref or ""
        try:
            if paper.source == "arxiv":
                meta = await sources.arxiv_metadata(ref)
            elif paper.source == "doi":
                meta = await sources.doi_metadata(ref)
            else:
                meta = sources.Metadata(pdf_url=ref)
            self._apply_metadata(paper, meta, overwrite=True)
            await self.session.commit()
            if not meta.pdf_url:
                raise IngestError(
                    "No free PDF is available for this DOI. Download it yourself and upload it."
                )
            data = await sources.download_pdf(meta.pdf_url, max_bytes)
        except sources.SourceError as exc:
            raise IngestError(str(exc)) from exc

        try:
            paper.page_count = storage.validate_pdf(data, self.settings)
        except storage.PdfError as exc:
            raise IngestError(str(exc)) from exc
        digest = storage.sha256(data)
        duplicate = (
            await self.session.execute(
                select(Paper.id).where(
                    Paper.profile_id == paper.profile_id,
                    Paper.sha256 == digest,
                    Paper.id != paper.id,
                )
            )
        ).scalar_one_or_none()
        if duplicate:
            raise IngestError("This paper is already in your library.")
        paper.sha256, path = storage.store_pdf(data, paper.profile_id, self.settings)
        paper.pdf_path = str(path)
        await self.session.commit()
        return data

    async def _parse(self, pdf: bytes, paper: Paper) -> ParsedDoc:
        fallback = parse_with_pdfium(pdf)
        if not self.settings.grobid_enabled:
            return fallback
        try:
            grobid = await parse_with_grobid(pdf, self.settings.grobid_url, fallback.page_count)
        except GrobidError as exc:
            log.warning("GROBID failed for %s: %s; using fallback parser", paper.id, exc)
            return fallback
        if grobid.text_chars >= GROBID_MIN_COVERAGE * max(1, fallback.text_chars):
            grobid.title = grobid.title or fallback.title
            return grobid
        log.info("GROBID text coverage too low for %s; using fallback parser", paper.id)
        return fallback

    @staticmethod
    def _apply_metadata(
        paper: Paper, meta: sources.Metadata | ParsedDoc, overwrite: bool = False
    ) -> None:
        """Fill fields. Source metadata (arXiv/Crossref) wins over what the parser guessed."""

        def put(field: str, value: Any) -> None:
            if value and (overwrite or not getattr(paper, field)):
                setattr(paper, field, value)

        put("title", meta.title)
        put("authors", list(meta.authors))
        put("abstract", meta.abstract)
        if isinstance(meta, sources.Metadata):
            put("year", meta.year)
            put("venue", meta.venue)
            put("doi", meta.doi)
            put("arxiv_id", meta.arxiv_id)

    async def _store_structure(self, paper: Paper, doc: ParsedDoc) -> list[Chunk]:
        await self.session.execute(delete(Chunk).where(Chunk.paper_id == paper.id))
        await self.session.execute(delete(Section).where(Section.paper_id == paper.id))
        sections = []
        for i, s in enumerate(doc.sections):
            start, end = s.pages
            section_row = Section(
                paper_id=paper.id, ordinal=i, heading=s.heading[:500], level=s.level,
                page_start=start, page_end=end,
            )  # fmt: skip
            self.session.add(section_row)
            sections.append(section_row)
        await self.session.flush()
        chunks = []
        for i, spec in enumerate(chunk_document(doc, self.settings.chunk_target_tokens)):
            chunk_row = Chunk(
                paper_id=paper.id,
                section_id=sections[spec.section_index].id,
                ordinal=i,
                kind=spec.kind,
                text=spec.text,
                page=spec.page,
                bbox=spec.bbox,
                token_count=spec.token_count,
            )
            self.session.add(chunk_row)
            chunks.append(chunk_row)
        await self.session.flush()
        paper.parser = doc.parser
        paper.page_count = doc.page_count or paper.page_count
        await self.session.commit()
        return chunks

    # ------------------------------------------------------------------ run

    async def run(self, paper_id: uuid.UUID) -> Paper | None:
        paper = await self.session.get(Paper, paper_id)
        if paper is None:
            return None
        job = Job(paper_id=paper.id, kind="ingest", state="running")
        self.session.add(job)
        paper.error = None
        paper.progress = {"warnings": []}
        warnings: list[str] = []
        ctx = CallContext(profile_id=paper.profile_id, paper_id=paper.id,
                          local_only=paper.local_only)  # fmt: skip

        try:
            await self._update(paper, job, PaperStatus.FETCHING, 5)
            pdf = await self._fetch(paper)

            await self._update(paper, job, PaperStatus.PARSING, 15)
            doc = await self._parse(pdf, paper)
            self._apply_metadata(paper, doc)
            chunks = await self._store_structure(paper, doc)
            if not chunks:
                raise IngestError(
                    "No text could be read from this PDF. It may be a scanned document; "
                    "scanned papers are not supported yet."
                )

            await self._update(paper, job, PaperStatus.EMBEDDING, 45, chunks=len(chunks))

            async def progress(done: int, total: int) -> None:
                await self._update(paper, job, PaperStatus.EMBEDDING, 45 + int(45 * done / total))

            try:
                await embed_chunks(self.session, self.router, chunks, ctx,
                                   self.settings.embed_batch_size, progress)  # fmt: skip
                await self.session.commit()
            except LLMError as exc:
                await self.session.rollback()
                await self._reload(paper, job)
                chunk_ids = select(Chunk.id).where(Chunk.paper_id == paper.id)
                await self.session.execute(
                    delete(ChunkEmbedding).where(ChunkEmbedding.chunk_id.in_(chunk_ids))
                )
                await self.session.commit()
                warnings.append(f"Search by meaning is not available for this paper: {exc.message}")

            await self._update(paper, job, PaperStatus.CHECKING, 92)
            try:
                result = await check_domain(self.router, paper.title, paper.abstract, ctx)
                if result:
                    paper.in_scope, paper.domain_score = result.in_scope, result.score
                    paper.domain_reason = result.reason
            except LLMError as exc:
                warnings.append(f"Topic check skipped: {exc.message}")

            paper.progress = {"warnings": warnings, "chunks": len(chunks),
                              "sections": len(doc.sections)}  # fmt: skip
            job.state = "done"
            await self._update(paper, job, PaperStatus.READY, 100, warnings=warnings)
        except IngestError as exc:
            await self._fail(paper, job, str(exc))
        except Exception as exc:  # unexpected: keep the message generic, log the detail
            log.exception("Import failed for paper %s", paper_id)
            await self._fail(paper, job, f"Import failed unexpectedly ({type(exc).__name__}).")
        return paper

    async def _reload(self, paper: Paper, job: Job) -> None:
        """After a rollback every object is expired; load them again (async-safe)."""
        await self.session.refresh(paper)
        await self.session.refresh(job)

    async def _fail(self, paper: Paper, job: Job, message: str) -> None:
        await self.session.rollback()
        await self._reload(paper, job)
        paper.error, job.error, job.state = message, message, "failed"
        await self._update(paper, job, PaperStatus.FAILED, job.pct or 0, error=message)
