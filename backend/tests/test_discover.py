"""Discover feed: source parsing, merging, refresh with robots.txt, and the API."""

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from readit.api import discover as discover_api
from readit.config import Settings
from readit.db.models import DiscoveredItem, DiscoveryRun
from readit.services.discover import http as dhttp
from readit.services.discover import sources as src
from readit.services.discover.config import DEFAULT, DiscoveryConfig, Feed, Organisation, Sources
from readit.services.discover.refresh import refresh, upsert

FIX = Path(__file__).parent / "fixtures"
SINCE = datetime(2026, 11, 1, tzinfo=UTC)
FEED = Feed(name="Example blog", org="Example Lab", url="https://research.example.com/rss")


@pytest.fixture(autouse=True)
def _fast_and_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dhttp, "DEFAULT_INTERVAL", 0.0)
    monkeypatch.setattr(dhttp, "MIN_INTERVAL", {})
    monkeypatch.setattr(dhttp, "check_public_url", lambda url: None)


# --------------------------------------------------------------------------- parsing


def test_parse_arxiv_listing() -> None:
    items = src.parse_arxiv_listing((FIX / "arxiv_listing.xml").read_text())
    assert [i.arxiv_id for i in items] == ["2611.00001", "2611.00002"]  # version removed
    first, second = items
    assert first.orgs == ["NVIDIA"] and first.categories == ["cs.LG", "cs.CL"]
    assert first.pdf_url == "https://arxiv.org/pdf/2611.00001" and first.key == "arxiv:2611.00001"
    assert second.title == "Graph Learning Revisited"


def test_parse_openalex_maps_orgs_by_lineage_and_rebuilds_abstract() -> None:
    orgs = [Organisation(name="NVIDIA", openalex_ids=["I4210127875"]),
            Organisation(name="Anthropic", openalex_ids=["I4387930290"])]  # fmt: skip
    a, b = src.parse_openalex(json.loads((FIX / "openalex.json").read_text()), orgs)
    assert a.arxiv_id == "2611.00001" and a.doi is None  # arXiv DOI folded into the arXiv ID
    assert a.orgs == ["NVIDIA"] and a.abstract == "We scale sparse attention."
    assert b.orgs == ["Anthropic"]  # matched through the institution's parent (lineage)
    assert b.doi == "10.1145/12345" and b.arxiv_id is None and b.pdf_url is None
    assert b.key == "doi:10.1145/12345"


def test_parse_hf_daily() -> None:
    items = src.parse_hf_daily(json.loads((FIX / "hf_daily.json").read_text()))
    assert [(i.arxiv_id, i.upvotes, i.orgs) for i in items] == [
        ("2611.00001", 42, ["NVIDIA"]), ("2611.00003", 7, [])
    ]  # fmt: skip


def test_parse_rss_and_atom_feeds() -> None:
    rss = src.parse_feed((FIX / "feed.rss.xml").read_text(), FEED, SINCE)
    assert [(i.title, i.kind, i.arxiv_id) for i in rss] == [
        ("Our new model", "paper", "2611.00004"),
        ("Team news", "post", None),
    ]  # the 2024 post is older than the window
    assert rss[0].orgs == ["Example Lab"] and rss[0].abstract == "Read the paper ."
    atom = src.parse_feed((FIX / "feed.atom.xml").read_text(), FEED, SINCE)
    assert [(i.title, i.url, i.kind) for i in atom] == [
        ("Atom post", "https://lab.example.org/posts/1", "post")
    ]


def test_research_page_links_and_articles() -> None:
    links = src.listing_links(
        (FIX / "research_listing.html").read_text(),
        "https://www.example.com/research",
        r"^/research/[a-z0-9-]+$",
    )
    assert links == [
        "https://www.example.com/research/agent-memory",
        "https://www.example.com/research/interpretability-update",
    ]  # other websites are never followed
    page_feed = Feed(
        name="Lab research", org="Lab", url="https://www.example.com/research", kind="page"
    )
    art = src.parse_article((FIX / "research_article.html").read_text(), links[0], page_feed)
    assert art is not None
    assert (art.title, art.abstract, art.arxiv_id, art.kind) == (
        "Components of Agent Memory", "How agents remember & forget.", "2611.00005", "paper"
    )  # fmt: skip
    assert art.published_at == datetime(2026, 11, 26, 9, tzinfo=UTC)
    pdf_art = src.parse_article(
        (FIX / "research_article_pdf.html").read_text(), links[1], page_feed
    )
    assert (
        pdf_art is not None
        and pdf_art.pdf_url == "https://www.example.com/papers/interp-update.pdf"
    )
    assert pdf_art.published_at == datetime(2026, 11, 25, tzinfo=UTC)


# --------------------------------------------------------------------------- merging


async def test_upsert_merges_the_same_paper_from_several_sources(session: AsyncSession) -> None:
    arxiv = src.parse_arxiv_listing((FIX / "arxiv_listing.xml").read_text())
    hf = src.parse_hf_daily(json.loads((FIX / "hf_daily.json").read_text()))
    assert await upsert(session, arxiv) == 2
    assert await upsert(session, hf) == 1  # 2611.00001 already known; 2611.00003 is new
    assert await upsert(session, hf) == 0

    future = src.Found(source="openalex", title="Issue paper", doi="10.1/x",
                       published_at=datetime(2999, 1, 1, tzinfo=UTC))  # fmt: skip
    await upsert(session, [future])
    stored = (
        await session.execute(select(DiscoveredItem).where(DiscoveredItem.doi == "10.1/x"))
    ).scalar_one()
    assert stored.published_at is not None and stored.published_at.year < 2999
    row = (
        await session.execute(select(DiscoveredItem).where(DiscoveredItem.arxiv_id == "2611.00001"))
    ).scalar_one()
    assert row.sources == ["arxiv", "huggingface"] and row.upvotes == 42
    assert row.orgs == ["NVIDIA"] and row.categories == ["cs.LG", "cs.CL"]


# --------------------------------------------------------------------------- refresh


def _mock_sources(router: respx.MockRouter, robots: str = "User-agent: *\nAllow: /") -> None:
    router.get("https://export.arxiv.org/api/query").respond(
        200, text=(FIX / "arxiv_listing.xml").read_text()
    )
    router.get("https://api.openalex.org/works").respond(
        200, json=json.loads((FIX / "openalex.json").read_text())
    )
    router.get("https://huggingface.co/api/daily_papers").respond(
        200, json=json.loads((FIX / "hf_daily.json").read_text())
    )
    router.get("https://research.example.com/robots.txt").respond(200, text=robots)
    router.get("https://research.example.com/rss").respond(
        200, text=(FIX / "feed.rss.xml").read_text()
    )


def _config(**kw: object) -> DiscoveryConfig:
    return DiscoveryConfig(
        organisations=[Organisation(name="NVIDIA", openalex_ids=["I4210127875"])],
        feeds=[FEED],
        days_back=60,
        **kw,  # type: ignore[arg-type]
    )


@respx.mock
async def test_refresh_all_sources(session: AsyncSession, settings: Settings) -> None:
    _mock_sources(respx.mock)
    runs = await refresh(session, settings, _config())
    assert [(r.source, r.ok, r.found) for r in runs] == [
        ("arXiv", True, 2),
        ("OpenAlex", True, 2),
        ("Hugging Face", True, 2),
        ("Example blog", True, 2),
    ]
    count = (await session.execute(select(func.count()).select_from(DiscoveredItem))).scalar_one()
    assert count == 6  # 2611.00001 appears in three sources but is stored once
    params = respx.mock.calls[1].request.url.params
    assert "authorships.institutions.lineage:I4210127875" in params["filter"]
    assert "primary_topic.field.id:17" in params["filter"]
    assert respx.mock.calls[0].request.headers["user-agent"].startswith("readIT/")


@respx.mock
async def test_robots_txt_is_respected_and_other_sources_continue(
    session: AsyncSession, settings: Settings
) -> None:
    _mock_sources(respx.mock, robots="User-agent: *\nDisallow: /")
    runs = await refresh(
        session, settings, _config(sources=Sources(openalex=False, huggingface=False))
    )
    by_source = {r.source: r for r in runs}
    assert by_source["arXiv"].ok
    assert not by_source["Example blog"].ok and "robots.txt" in (
        by_source["Example blog"].error or ""
    )
    assert (await session.execute(select(func.count()).select_from(DiscoveryRun))).scalar_one() == 2


# --------------------------------------------------------------------------- API


@pytest.fixture
async def seeded(session: AsyncSession) -> list[DiscoveredItem]:
    await upsert(session, src.parse_arxiv_listing((FIX / "arxiv_listing.xml").read_text()))
    await upsert(session, src.parse_hf_daily(json.loads((FIX / "hf_daily.json").read_text())))
    await upsert(session, src.parse_feed((FIX / "feed.rss.xml").read_text(), FEED, SINCE))
    return list((await session.execute(select(DiscoveredItem))).scalars())


async def test_list_filters(client: httpx.AsyncClient, seeded: list[DiscoveredItem]) -> None:
    async def titles(**params: object) -> list[str]:
        body = (await client.get("/api/discover", params={"days": 365, **params})).json()
        return [i["title"] for i in body["items"]]

    assert len(await titles()) == 5
    assert await titles(org="NVIDIA") == ["Sparse Attention at Scale"]
    assert await titles(source="huggingface", sort="trending") == [
        "Sparse Attention at Scale",
        "Trending Thing",
    ]
    assert set(await titles(source="feeds")) == {"Our new model", "Team news"}
    assert await titles(kind="post") == ["Team news"]
    assert await titles(q="graph") == ["Graph Learning Revisited"]
    body = (await client.get("/api/discover", params={"days": 365, "limit": 2})).json()
    assert body["total"] == 5 and len(body["items"]) == 2
    assert "Google" in body["organisations"]


async def test_import_marks_item_in_library(
    client: httpx.AsyncClient, seeded: list[DiscoveredItem], enqueued: list[uuid.UUID]
) -> None:
    item = next(i for i in seeded if i.arxiv_id == "2611.00001")
    result = (await client.post(f"/api/discover/{item.id}/import")).json()
    assert result["paper"]["title"] == "Sparse Attention at Scale"  # real title right away
    assert result["paper"]["arxiv_id"] == "2611.00001" and len(enqueued) == 1
    again = (await client.post(f"/api/discover/{item.id}/import")).json()
    assert again["duplicate"] and len(enqueued) == 1

    listed = (await client.get("/api/discover", params={"days": 365, "org": "NVIDIA"})).json()[
        "items"
    ]
    assert listed[0]["paper_id"] == result["paper"]["id"]


@respx.mock
async def test_import_post_finds_pdf_on_page_or_explains(
    client: httpx.AsyncClient, seeded: list[DiscoveredItem], session: AsyncSession
) -> None:
    respx.get("https://research.example.com/robots.txt").respond(200, text="")
    respx.get("https://research.example.com/blog/team").respond(200, text="<p>No paper here.</p>")
    post = next(i for i in seeded if i.title == "Team news")
    resp = await client.post(f"/api/discover/{post.id}/import")
    assert resp.status_code == 422 and "does not link to a paper" in resp.json()["detail"]

    respx.get("https://research.example.com/blog/team").respond(
        200, text='<a href="https://arxiv.org/abs/2611.00009">paper</a>'
    )
    ok = (await client.post(f"/api/discover/{post.id}/import")).json()
    assert ok["paper"]["arxiv_id"] == "2611.00009"


async def test_hide_refresh_and_settings(
    client: httpx.AsyncClient, seeded: list[DiscoveredItem], monkeypatch: pytest.MonkeyPatch
) -> None:
    item = seeded[0]
    assert (await client.post(f"/api/discover/{item.id}/hide")).status_code == 204
    titles = [
        i["title"]
        for i in (await client.get("/api/discover", params={"days": 365})).json()["items"]
    ]
    assert item.title not in titles

    started: list[bool] = []
    client._transport.app.dependency_overrides[discover_api.get_refresh_trigger] = lambda: (
        lambda: started.append(True)
    )  # type: ignore[attr-defined]
    assert (await client.post("/api/discover/refresh")).status_code == 202 and started == [True]

    cfg = (await client.get("/api/discover/settings")).json()
    assert [o["name"] for o in cfg["organisations"]] == [o.name for o in DEFAULT.organisations]
    cfg["organisations"].append({"name": "Amazon", "openalex_ids": ["I1311688040"]})
    saved = (await client.put("/api/discover/settings", json=cfg)).json()
    assert saved["organisations"][-1]["name"] == "Amazon"
    assert (await client.get("/api/discover/settings")).json()["organisations"][-1][
        "name"
    ] == "Amazon"

    cfg["feeds"][0]["link_pattern"] = "([unclosed"
    assert (await client.put("/api/discover/settings", json=cfg)).status_code == 422
