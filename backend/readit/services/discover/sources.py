"""Discover sources: arXiv, OpenAlex, Hugging Face Daily Papers, company feeds and pages.

Each source has a pure `parse_*` function (tested offline) and an async `fetch_*` function.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlparse

from readit.services.discover.config import DiscoveryConfig, Feed, Organisation
from readit.services.discover.http import PoliteClient

ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV_NS = "{http://arxiv.org/schemas/atom}"
ARXIV_IN_TEXT = re.compile(r"arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5})(?:v\d+)?", re.IGNORECASE)
PDF_LINK = re.compile(r'href="([^"]+\.pdf)(?:[?#][^"]*)?"', re.IGNORECASE)
MAX_ABSTRACT = 4000


@dataclass
class Found:
    source: str
    title: str
    kind: str = "paper"  # paper | post
    authors: list[str] = field(default_factory=list)
    orgs: list[str] = field(default_factory=list)
    abstract: str | None = None
    arxiv_id: str | None = None  # without version
    doi: str | None = None
    url: str | None = None
    pdf_url: str | None = None
    categories: list[str] = field(default_factory=list)
    upvotes: int | None = None
    published_at: datetime | None = None

    @property
    def key(self) -> str:
        if self.arxiv_id:
            return f"arxiv:{self.arxiv_id}"
        if self.doi:
            return f"doi:{self.doi.lower()}"
        return f"url:{canonical_url(self.url or self.title)}"


def canonical_url(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc.lower()}{p.path.rstrip('/')}" if p.netloc else url


def clean(text: str | None, limit: int = MAX_ABSTRACT) -> str | None:
    if not text:
        return None
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", html.unescape(text)).strip()
    return text[:limit] or None


def strip_version(arxiv_id: str) -> str:
    return re.sub(r"v\d+$", "", arxiv_id)


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


# --------------------------------------------------------------------------- arXiv


def parse_arxiv_listing(xml_text: str) -> list[Found]:
    root = ET.fromstring(xml_text)
    out = []
    for entry in root.findall(f"{ATOM}entry"):
        abs_url = entry.findtext(f"{ATOM}id") or ""
        m = ARXIV_IN_TEXT.search(abs_url)
        title = clean(entry.findtext(f"{ATOM}title"), 500)
        if not m or not title:
            continue
        arxiv_id = m.group(1)
        affiliations = {
            a.text.strip()
            for a in entry.iter(f"{ARXIV_NS}affiliation")
            if a.text and a.text.strip()
        }
        out.append(
            Found(
                source="arxiv",
                title=title,
                authors=[
                    n
                    for a in entry.findall(f"{ATOM}author")
                    if (n := clean(a.findtext(f"{ATOM}name"), 200))
                ],
                orgs=sorted(affiliations),
                abstract=clean(entry.findtext(f"{ATOM}summary")),
                arxiv_id=arxiv_id,
                doi=clean(entry.findtext(f"{ARXIV_NS}doi"), 200),
                url=f"https://arxiv.org/abs/{arxiv_id}",
                pdf_url=f"https://arxiv.org/pdf/{arxiv_id}",
                categories=[t for c in entry.findall(f"{ATOM}category") if (t := c.get("term"))],
                published_at=_dt(entry.findtext(f"{ATOM}published")),
            )
        )
    return out


async def fetch_arxiv(client: PoliteClient, config: DiscoveryConfig) -> list[Found]:
    query = " OR ".join(f"cat:{c}" for c in config.arxiv_categories)
    resp = await client.get(
        "https://export.arxiv.org/api/query",
        params={
            "search_query": query,
            "sortBy": "submittedDate",
            "sortOrder": "descending",
            "max_results": str(config.arxiv_max_results),
        },
    )
    return parse_arxiv_listing(resp.text)


# --------------------------------------------------------------------------- OpenAlex


def _abstract_from_index(index: dict[str, list[int]] | None) -> str | None:
    if not index:
        return None
    positions = [(pos, word) for word, poss in index.items() for pos in poss]
    return clean(" ".join(word for _, word in sorted(positions)))


def parse_openalex(data: dict[str, object], orgs: list[Organisation]) -> list[Found]:
    id_to_org = {i: o.name for o in orgs for i in o.openalex_ids}
    out = []
    results = data.get("results")
    for work in results if isinstance(results, list) else []:
        if not isinstance(work, dict) or not work.get("title"):
            continue
        ids = work.get("ids") or {}
        arxiv = ARXIV_IN_TEXT.search(str(ids.get("arxiv") or ""))
        doi = str(ids.get("doi") or work.get("doi") or "").replace("https://doi.org/", "") or None
        if doi and doi.lower().startswith("10.48550/arxiv."):
            arxiv = arxiv or re.search(r"(\d{4}\.\d{4,5})", doi)
            doi = None
        matched: set[str] = set()
        authors = []
        for a in work.get("authorships") or []:
            name = (a.get("author") or {}).get("display_name")
            if name:
                authors.append(name)
            for inst in a.get("institutions") or []:
                for iid in [inst.get("id", "")] + list(inst.get("lineage") or []):
                    short = str(iid).rsplit("/", 1)[-1]
                    if short in id_to_org:
                        matched.add(id_to_org[short])
        best = work.get("best_oa_location") or {}
        primary = work.get("primary_location") or {}
        arxiv_id = arxiv.group(1) if arxiv else None
        pdf_url = (
            best.get("pdf_url")
            or primary.get("pdf_url")
            or (f"https://arxiv.org/pdf/{arxiv_id}" if arxiv_id else None)
        )
        out.append(
            Found(
                source="openalex",
                title=clean(work["title"], 500) or "",
                authors=authors[:50],
                orgs=sorted(matched),
                abstract=_abstract_from_index(work.get("abstract_inverted_index")),
                arxiv_id=arxiv_id,
                doi=doi,
                url=(
                    f"https://arxiv.org/abs/{arxiv_id}"
                    if arxiv_id
                    else primary.get("landing_page_url") or best.get("landing_page_url")
                ),
                pdf_url=pdf_url,
                categories=[
                    c
                    for c in [
                        ((work.get("primary_topic") or {}).get("subfield") or {}).get(
                            "display_name"
                        )
                    ]
                    if c
                ],
                published_at=_dt(work.get("publication_date")),
            )
        )
    return out


async def fetch_openalex(
    client: PoliteClient, config: DiscoveryConfig, api_key: str = ""
) -> list[Found]:
    ids = [i for o in config.organisations for i in o.openalex_ids]
    if not ids:
        return []
    since = (date.today() - timedelta(days=config.days_back)).isoformat()
    found: list[Found] = []
    for start in range(0, len(ids), 40):  # OpenAlex allows up to ~50 OR values per filter
        found += await _openalex_pages(client, config, ids[start : start + 40], since, api_key)
    return found


async def _openalex_pages(
    client: PoliteClient, config: DiscoveryConfig, ids: list[str], since: str, api_key: str,
    max_pages: int = 3,
) -> list[Found]:  # fmt: skip
    found: list[Found] = []
    for page in range(1, max_pages + 1):
        params = {
            "filter": f"authorships.institutions.lineage:{'|'.join(ids)},"
            f"from_publication_date:{since},primary_topic.field.id:17",
            "sort": "publication_date:desc",
            "per-page": "100",
            "page": str(page),
            "select": "id,title,publication_date,ids,doi,authorships,best_oa_location,"
            "primary_location,abstract_inverted_index,primary_topic",
        }
        if api_key:
            params["api_key"] = api_key
        resp = await client.get("https://api.openalex.org/works", params=params)
        data = resp.json()
        found += parse_openalex(data, config.organisations)
        if len(data.get("results") or []) < 100:
            break
    return found


# --------------------------------------------------------------------------- Hugging Face


def parse_hf_daily(items: list[dict[str, object]]) -> list[Found]:
    out = []
    for item in items:
        paper = item.get("paper") if isinstance(item.get("paper"), dict) else item
        assert isinstance(paper, dict)
        arxiv_id = str(paper.get("id") or "")
        title = clean(str(paper.get("title") or item.get("title") or ""), 500)
        if not re.fullmatch(r"\d{4}\.\d{4,5}", arxiv_id) or not title:
            continue
        org = paper.get("organization") or item.get("organization")
        org_name = (org.get("fullname") or org.get("name")) if isinstance(org, dict) else None
        upvotes = paper.get("upvotes")
        out.append(
            Found(
                source="huggingface",
                title=title,
                authors=[
                    a["name"]
                    for a in paper.get("authors") or []
                    if isinstance(a, dict) and a.get("name")
                ][:50],
                orgs=[org_name] if org_name else [],
                abstract=clean(str(paper.get("summary") or item.get("summary") or "")),
                arxiv_id=arxiv_id,
                url=f"https://huggingface.co/papers/{arxiv_id}",
                pdf_url=f"https://arxiv.org/pdf/{arxiv_id}",
                upvotes=int(upvotes)
                if isinstance(upvotes, int | str) and str(upvotes).isdigit()
                else None,
                published_at=_dt(str(paper.get("publishedAt") or item.get("publishedAt") or "")),
            )
        )
    return out


async def fetch_huggingface(client: PoliteClient, config: DiscoveryConfig) -> list[Found]:
    resp = await client.get("https://huggingface.co/api/daily_papers", params={"limit": "100"})
    data = resp.json()
    return parse_hf_daily(data if isinstance(data, list) else [])


# --------------------------------------------------------------------------- feeds and pages


def parse_feed(xml_text: str, feed: Feed, since: datetime) -> list[Found]:
    """RSS 2.0 or Atom. Posts that link to an arXiv paper become that paper."""
    root = ET.fromstring(xml_text)
    entries = root.findall("./channel/item") or root.findall(f"{ATOM}entry")
    out = []
    for e in entries:
        is_atom = e.tag == f"{ATOM}entry"
        title = clean(e.findtext(f"{ATOM}title") if is_atom else e.findtext("title"), 500)
        if is_atom:
            link_el = e.find(f"{ATOM}link[@rel='alternate']")
            if link_el is None:
                link_el = e.find(f"{ATOM}link")
            link = link_el.get("href") if link_el is not None else None
            body = e.findtext(f"{ATOM}summary") or e.findtext(f"{ATOM}content") or ""
            when = _dt(e.findtext(f"{ATOM}published") or e.findtext(f"{ATOM}updated"))
        else:
            link = (e.findtext("link") or "").strip() or None
            body = (
                e.findtext("description")
                or e.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")
                or ""
            )
            when = _dt(e.findtext("pubDate"))
        if not title or not link or (when and when < since):
            continue
        arxiv = ARXIV_IN_TEXT.search(f"{link} {body}")
        arxiv_id = arxiv.group(1) if arxiv else None
        out.append(
            Found(
                source=f"feed:{feed.name}",
                kind="paper" if arxiv_id else "post",
                title=title,
                orgs=[feed.org] if feed.org else [],
                abstract=clean(body, 1500),
                arxiv_id=arxiv_id,
                url=link,
                pdf_url=f"https://arxiv.org/pdf/{arxiv_id}" if arxiv_id else None,
                published_at=when,
            )
        )
    return out


def _meta(page: str, *names: str) -> str | None:
    for name in names:
        m = re.search(
            rf'<meta[^>]+(?:property|name)="{re.escape(name)}"[^>]+content="([^"]*)"',
            page,
            re.IGNORECASE,
        ) or re.search(
            rf'<meta[^>]+content="([^"]*)"[^>]+(?:property|name)="{re.escape(name)}"',
            page,
            re.IGNORECASE,
        )
        if m and m.group(1).strip():
            return html.unescape(m.group(1).strip())
    return None


def listing_links(page: str, base_url: str, pattern: str) -> list[str]:
    """Article links on a listing page: same website only, matching `pattern`, no query strings."""
    regex = re.compile(pattern)
    host = urlparse(base_url).netloc.lower()
    links: list[str] = []
    for href in re.findall(r'href="([^"]+)"', page):
        url = urlparse(urljoin(base_url, html.unescape(href)))
        if url.netloc.lower() != host or not regex.search(url.path):
            continue
        full = f"{url.scheme}://{url.netloc}{url.path}"
        if full not in links:
            links.append(full)
    return links


def parse_article(page: str, url: str, feed: Feed) -> Found | None:
    title = _meta(page, "og:title", "twitter:title")
    if not title:
        m = re.search(r"<title[^>]*>(.*?)</title>", page, re.IGNORECASE | re.DOTALL)
        title = m.group(1) if m else None
    title = clean(title, 500)
    if not title:
        return None
    when = _dt(_meta(page, "article:published_time", "date", "citation_publication_date"))
    if when is None and (m := re.search(r'<time[^>]+datetime="([^"]+)"', page)):
        when = _dt(m.group(1))
    arxiv = ARXIV_IN_TEXT.search(page)
    pdf = _meta(page, "citation_pdf_url")
    if not pdf and (m := PDF_LINK.search(page)):
        pdf = urljoin(url, m.group(1))
    arxiv_id = arxiv.group(1) if arxiv else None
    return Found(
        source=f"feed:{feed.name}",
        kind="paper" if (arxiv_id or pdf) else "post",
        title=title,
        orgs=[feed.org] if feed.org else [],
        abstract=clean(_meta(page, "og:description", "description"), 1500),
        arxiv_id=arxiv_id,
        url=url,
        pdf_url=pdf or (f"https://arxiv.org/pdf/{arxiv_id}" if arxiv_id else None),
        published_at=when,
    )


async def fetch_feed(
    client: PoliteClient,
    feed: Feed,
    config: DiscoveryConfig,
    known_urls: set[str],
    max_new_pages: int = 12,
) -> list[Found]:
    since = datetime.now(UTC) - timedelta(days=config.days_back)
    resp = await client.get(feed.url, check_robots=True)
    if feed.kind == "rss":
        try:
            return parse_feed(resp.text, feed, since)
        except ET.ParseError as exc:
            raise ValueError(f"{feed.name}: the feed is not valid RSS/Atom") from exc
    # A research listing page: read only articles we have not seen yet, a few per refresh.
    links = listing_links(resp.text, str(resp.url), feed.link_pattern or r".")
    out: list[Found] = []
    for link in [u for u in links if canonical_url(u) not in known_urls][:max_new_pages]:
        try:
            article = await client.get(link, check_robots=True)
        except Exception:
            continue
        if (found := parse_article(article.text, link, feed)) is not None:
            out.append(found)
    return out


def find_pdf_in_page(page: str, url: str) -> tuple[str | None, str | None]:
    """(arxiv_id, pdf_url) found in a web page, used when importing a research post."""
    arxiv = ARXIV_IN_TEXT.search(page)
    if arxiv:
        return arxiv.group(1), f"https://arxiv.org/pdf/{arxiv.group(1)}"
    pdf = _meta(page, "citation_pdf_url")
    if not pdf and (m := PDF_LINK.search(page)):
        pdf = urljoin(url, m.group(1))
    return None, pdf
