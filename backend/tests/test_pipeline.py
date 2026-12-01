"""The import pipeline end to end, with fake GROBID, arXiv and AI providers."""

from pathlib import Path

import httpx
import pytest
import respx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from readit.config import Settings
from readit.db.models import Chunk, ChunkEmbedding, Job, Paper, PaperStatus, Profile, Section
from readit.events import NullPublisher
from readit.llm.backends import FakeBackend
from readit.llm.router import LLMRouter
from readit.llm.types import LLMErrorCode
from readit.services.ingest import storage
from readit.services.ingest.pipeline import Ingest
from tests.pdfs import blank_pdf, make_pdf

FIXTURES = Path(__file__).parent / "fixtures"


async def _uploaded(
    session: AsyncSession, profile: Profile, settings: Settings, pdf: bytes
) -> Paper:
    digest, path = storage.store_pdf(pdf, profile.id, settings)
    paper = Paper(profile_id=profile.id, title="upload name", source="upload", sha256=digest,
                  pdf_path=str(path), status=PaperStatus.QUEUED)  # fmt: skip
    session.add(paper)
    await session.commit()
    return paper


async def _count(session: AsyncSession, model: type, paper: Paper) -> int:
    col = model.paper_id if hasattr(model, "paper_id") else None  # type: ignore[attr-defined]
    return (
        await session.execute(select(func.count()).select_from(model).where(col == paper.id))
    ).scalar_one()


@respx.mock
async def test_upload_with_grobid_unreachable_uses_fallback(
    session: AsyncSession, settings: Settings, profile: Profile, router: LLMRouter
) -> None:
    respx.post("http://grobid.test/api/processFulltextDocument").mock(
        side_effect=httpx.ConnectError("refused")
    )
    paper = await _uploaded(session, profile, settings, make_pdf())
    pub = NullPublisher()
    await Ingest(session, settings, router, pub).run(paper.id)

    assert paper.status == PaperStatus.READY, paper.error
    assert paper.parser == "pdfium"
    assert paper.title == "upload name"  # the user's title is kept over the parser's guess
    assert paper.abstract and "attention" in paper.abstract
    chunks = await _count(session, Chunk, paper)
    assert chunks > 0 and await _count(session, Section, paper) == 5
    embedded = (
        await session.execute(select(func.count()).select_from(ChunkEmbedding))
    ).scalar_one()
    assert embedded == chunks
    assert paper.progress == {"warnings": [], "chunks": chunks, "sections": 5}
    statuses = [e["status"] for e in pub.events]
    assert statuses[0] == "fetching" and statuses[-1] == "ready"
    assert {"parsing", "embedding", "checking"} <= set(statuses)
    job = (await session.execute(select(Job))).scalar_one()
    assert (job.state, job.pct) == ("done", 100)


@respx.mock
async def test_grobid_result_used_when_good(
    session: AsyncSession, settings: Settings, profile: Profile, router: LLMRouter
) -> None:
    tei = (FIXTURES / "grobid.tei.xml").read_text()
    # Pad the TEI so its text covers the fallback parser's text.
    tei = tei.replace("Recurrent networks process words one by one.", "Recurrent networks. " * 200)
    respx.post("http://grobid.test/api/processFulltextDocument").respond(200, text=tei)
    paper = await _uploaded(session, profile, settings, make_pdf())
    paper.title = None
    await session.commit()
    await Ingest(session, settings, router, NullPublisher()).run(paper.id)
    assert paper.parser == "grobid" and paper.title == "Attention Is a Test"
    assert paper.authors == ["Ada Lovelace", "Alan Turing"]
    eq = (await session.execute(select(Chunk).where(Chunk.kind == "equation"))).scalar_one()
    assert eq.page == 4 and eq.bbox == [100.0, 300.0, 300.0, 30.0]


async def test_blank_pdf_fails_with_clear_message(
    session: AsyncSession, settings: Settings, profile: Profile, router: LLMRouter
) -> None:
    no_grobid = settings.model_copy(update={"grobid_enabled": False})
    paper = await _uploaded(session, profile, settings, blank_pdf(2))
    pub = NullPublisher()
    await Ingest(session, no_grobid, router, pub).run(paper.id)
    assert paper.status == PaperStatus.FAILED
    assert paper.error and "scanned" in paper.error
    assert pub.events[-1]["status"] == "failed" and pub.events[-1]["error"] == paper.error


async def test_embedding_failure_is_a_warning(
    session: AsyncSession, settings: Settings, profile: Profile
) -> None:
    fake = FakeBackend(fail_code=LLMErrorCode.PROVIDER_AUTH)
    cfg = settings.model_copy(update={"grobid_enabled": False, "default_model_embed": "fake/fail"})
    r = LLMRouter(session, cfg, backend=fake, fake_backend=fake, allow_fake=True)
    paper = await _uploaded(session, profile, settings, make_pdf())
    await Ingest(session, cfg, r, NullPublisher()).run(paper.id)
    assert paper.status == PaperStatus.READY
    assert paper.progress and "Search by meaning is not available" in paper.progress["warnings"][0]
    assert (
        await session.execute(select(func.count()).select_from(ChunkEmbedding))
    ).scalar_one() == 0


async def test_retry_replaces_structure(
    session: AsyncSession, settings: Settings, profile: Profile, router: LLMRouter
) -> None:
    cfg = settings.model_copy(update={"grobid_enabled": False})
    paper = await _uploaded(session, profile, settings, make_pdf())
    await Ingest(session, cfg, router, NullPublisher()).run(paper.id)
    first = await _count(session, Chunk, paper)
    await Ingest(session, cfg, router, NullPublisher()).run(paper.id)
    assert await _count(session, Chunk, paper) == first  # not doubled
    embedded = (
        await session.execute(select(func.count()).select_from(ChunkEmbedding))
    ).scalar_one()
    assert embedded == first


@respx.mock
async def test_arxiv_import_downloads_and_fills_metadata(
    session: AsyncSession,
    settings: Settings,
    profile: Profile,
    router: LLMRouter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("readit.services.ingest.sources.check_public_url", lambda url: None)
    respx.get("https://export.arxiv.org/api/query").respond(
        200, text=(FIXTURES / "arxiv.atom.xml").read_text()
    )
    respx.get("https://arxiv.org/pdf/1706.03762").respond(200, content=make_pdf())
    cfg = settings.model_copy(update={"grobid_enabled": False})
    paper = Paper(profile_id=profile.id, source="arxiv", source_ref="1706.03762",
                  arxiv_id="1706.03762", status=PaperStatus.QUEUED)  # fmt: skip
    session.add(paper)
    await session.commit()
    await Ingest(session, cfg, router, NullPublisher()).run(paper.id)
    assert paper.status == PaperStatus.READY, paper.error
    assert paper.title == "Attention Is All You Need" and paper.year == 2017
    assert paper.authors == ["Ashish Vaswani", "Noam Shazeer"]
    assert paper.abstract and paper.abstract.startswith("The dominant")  # arXiv beats parser
    assert paper.pdf_path and Path(paper.pdf_path).exists() and paper.page_count == 2


@respx.mock
async def test_arxiv_link_returning_html_fails_clearly(
    session: AsyncSession,
    settings: Settings,
    profile: Profile,
    router: LLMRouter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("readit.services.ingest.sources.check_public_url", lambda url: None)
    respx.get("https://export.arxiv.org/api/query").respond(
        200, text=(FIXTURES / "arxiv.atom.xml").read_text()
    )
    respx.get("https://arxiv.org/pdf/1706.03762").respond(200, text="<html>captcha</html>")
    paper = Paper(profile_id=profile.id, source="arxiv", source_ref="1706.03762",
                  status=PaperStatus.QUEUED)  # fmt: skip
    session.add(paper)
    await session.commit()
    await Ingest(session, settings, router, NullPublisher()).run(paper.id)
    assert paper.status == PaperStatus.FAILED
    assert paper.error and "did not return a PDF" in paper.error
    assert paper.title == "Attention Is All You Need"  # metadata kept for the user
