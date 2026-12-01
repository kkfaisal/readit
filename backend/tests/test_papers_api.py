"""Papers API: upload, import, list/search, update, retry, delete, PDF, structure."""

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from readit.config import Settings
from readit.db.models import Paper, PaperStatus, Profile
from readit.events import NullPublisher
from readit.llm.router import LLMRouter
from readit.services.ingest.pipeline import Ingest
from tests.pdfs import make_pdf

PDF = make_pdf()


def _files(*items: tuple[str, bytes]) -> list[tuple[str, tuple[str, bytes, str]]]:
    return [("files", (name, data, "application/pdf")) for name, data in items]


async def _upload(client: httpx.AsyncClient, name: str = "My_Paper.pdf", data: bytes = PDF) -> dict:
    resp = await client.post("/api/papers", files=_files((name, data)))
    assert resp.status_code == 200, resp.text
    return resp.json()[0]


async def test_upload_queues_import(client: httpx.AsyncClient, enqueued: list[uuid.UUID]) -> None:
    result = await _upload(client)
    paper = result["paper"]
    assert result["error"] is None and not result["duplicate"]
    assert paper["title"] == "My Paper" and paper["status"] == "queued"
    assert paper["page_count"] == 2 and paper["source"] == "upload"
    assert enqueued == [uuid.UUID(paper["id"])]


async def test_upload_duplicate_and_bad_files(
    client: httpx.AsyncClient, enqueued: list[uuid.UUID]
) -> None:
    await _upload(client)
    resp = await client.post(
        "/api/papers",
        files=_files(("again.pdf", PDF), ("notes.pdf", b"hello"), ("broken.pdf", b"%PDF-1.7 junk")),
    )
    again, notes, broken = resp.json()
    assert again["duplicate"] and again["paper"]["title"] == "My Paper"
    assert notes["error"] == "This file is not a PDF."
    assert broken["error"] and "could not be opened" in broken["error"]
    assert len(enqueued) == 1


async def test_upload_too_big(client: httpx.AsyncClient, settings: Settings) -> None:
    settings.max_upload_mb = 0
    result = await _upload(client)
    assert result["error"] == "The file is larger than 0 MB."


async def test_import_arxiv_and_duplicate(
    client: httpx.AsyncClient, enqueued: list[uuid.UUID]
) -> None:
    first = (await client.post("/api/papers/import", json={"source": "arXiv:1706.03762v5"})).json()
    assert first["paper"]["arxiv_id"] == "1706.03762v5" and first["paper"]["status"] == "queued"
    again = (
        await client.post("/api/papers/import", json={"source": "https://arxiv.org/abs/1706.03762"})
    ).json()
    assert again["duplicate"] and again["paper"]["id"] == first["paper"]["id"]
    assert len(enqueued) == 1


async def test_import_bad_source(client: httpx.AsyncClient) -> None:
    resp = await client.post("/api/papers/import", json={"source": "not a paper"})
    assert resp.status_code == 422 and "arXiv ID" in resp.json()["detail"]


async def test_list_search_and_filters(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    router: LLMRouter,
) -> None:
    pid = (await _upload(client, "Attention.pdf"))["paper"]["id"]
    await Ingest(
        session, settings.model_copy(update={"grobid_enabled": False}), router, NullPublisher()
    ).run(uuid.UUID(pid))
    await client.post("/api/papers/import", json={"source": "2106.09685"})

    async def ids(**params: str) -> list[str]:
        return [p["id"] for p in (await client.get("/api/papers", params=params)).json()]

    assert len(await ids()) == 2
    assert await ids(status="ready") == [pid]
    assert len(await ids(status="active")) == 1
    assert await ids(q="gradient descent") == [pid]  # matches the paper's text, not its title
    assert await ids(q="nothing-like-this") == []
    await client.patch(f"/api/papers/{pid}", json={"tags": ["NLP", "nlp ", "transformers"]})
    assert await ids(tag="nlp") == [pid]
    titles = [
        p["title"] for p in (await client.get("/api/papers", params={"sort": "title"})).json()
    ]
    assert titles == sorted(titles, key=str.lower)


async def test_patch_paper(client: httpx.AsyncClient) -> None:
    pid = (await _upload(client))["paper"]["id"]
    body = (
        await client.patch(
            f"/api/papers/{pid}",
            json={
                "tags": ["NLP", "nlp", " Vision "],
                "reading_status": "reading",
                "local_only": True,
            },
        )
    ).json()
    assert body["tags"] == ["NLP", "Vision"]
    assert body["reading_status"] == "reading" and body["local_only"] is True
    bad = await client.patch(f"/api/papers/{pid}", json={"reading_status": "later"})
    assert bad.status_code == 422


async def test_retry_rules(
    client: httpx.AsyncClient, session: AsyncSession, enqueued: list[uuid.UUID]
) -> None:
    pid = (await _upload(client))["paper"]["id"]
    assert (await client.post(f"/api/papers/{pid}/retry")).status_code == 409  # still queued

    paper = await session.get(Paper, uuid.UUID(pid))
    assert paper is not None
    paper.status, paper.error = PaperStatus.FAILED, "boom"
    await session.commit()
    body = (await client.post(f"/api/papers/{pid}/retry")).json()
    assert body["status"] == "queued" and body["error"] is None
    assert enqueued.count(uuid.UUID(pid)) == 2

    # A paper stuck mid-import for a long time (worker crashed) can be retried too.
    paper.status = PaperStatus.PARSING
    paper.updated_at = datetime.now(UTC) - timedelta(hours=1)
    await session.commit()
    paper.updated_at = datetime.now(UTC) - timedelta(hours=1)  # onupdate bumped it
    await session.commit()
    assert (await client.post(f"/api/papers/{pid}/retry")).status_code == 200


async def test_pdf_structure_and_delete(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    router: LLMRouter,
    profile: Profile,
) -> None:
    pid = (await _upload(client))["paper"]["id"]
    await Ingest(
        session, settings.model_copy(update={"grobid_enabled": False}), router, NullPublisher()
    ).run(uuid.UUID(pid))

    pdf = await client.get(f"/api/papers/{pid}/pdf")
    assert pdf.status_code == 200 and pdf.content == PDF
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["content-disposition"].startswith("inline")

    structure = (await client.get(f"/api/papers/{pid}/structure")).json()
    assert structure["parser"] == "pdfium"
    assert [s["heading"] for s in structure["sections"]][1:3] == ["Abstract", "1 Introduction"]
    assert structure["sections"][2]["chunks"][0]["page"] == 1

    paper = await session.get(Paper, uuid.UUID(pid))
    assert paper is not None and paper.pdf_path
    path = Path(paper.pdf_path)
    assert path.exists()
    assert (await client.delete(f"/api/papers/{pid}")).status_code == 204
    assert not path.exists()
    assert (await client.get(f"/api/papers/{pid}")).status_code == 404


async def test_other_profiles_paper_is_hidden(
    client: httpx.AsyncClient, session: AsyncSession, profile: Profile
) -> None:
    other = Profile(name="Other")
    session.add(other)
    await session.flush()
    paper = Paper(profile_id=other.id, title="Secret", status=PaperStatus.READY)
    session.add(paper)
    await session.commit()
    assert (await client.get(f"/api/papers/{paper.id}")).status_code == 404
    assert [p["title"] for p in (await client.get("/api/papers")).json()] == []
