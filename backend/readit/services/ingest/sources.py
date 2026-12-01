"""Where a paper comes from: arXiv IDs, DOIs and direct PDF links (ING-2)."""

from __future__ import annotations

import ipaddress
import re
import socket
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlparse

import httpx

from readit import __version__
from readit.security.tls import ssl_context

USER_AGENT = f"readIT/{__version__} (open-source paper reader)"

ARXIV_ID = r"(?:\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?"
_ARXIV_BARE = re.compile(rf"^(?:arxiv:)?\s*({ARXIV_ID})$", re.IGNORECASE)
_ARXIV_URL = re.compile(rf"arxiv\.org/(?:abs|pdf|html)/({ARXIV_ID})(?:\.pdf)?", re.IGNORECASE)
_DOI = re.compile(r"(10\.\d{4,9}/\S+)", re.IGNORECASE)
_ARXIV_DOI = re.compile(rf"^10\.48550/arxiv\.({ARXIV_ID})$", re.IGNORECASE)

SourceKind = Literal["arxiv", "doi", "url"]


class SourceError(ValueError):
    """The input could not be understood or fetched. The message is shown to the user."""


@dataclass(frozen=True)
class Source:
    kind: SourceKind
    ref: str  # arXiv ID, DOI or URL


@dataclass
class Metadata:
    title: str | None = None
    authors: list[str] = field(default_factory=list)
    abstract: str | None = None
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    pdf_url: str | None = None


def parse_source(text: str) -> Source:
    value = text.strip()
    if not value:
        raise SourceError("Enter an arXiv ID, a DOI or a link to a PDF.")
    if m := _ARXIV_BARE.match(value):
        return Source("arxiv", m.group(1))
    if m := _ARXIV_URL.search(value):
        return Source("arxiv", m.group(1))
    if value.lower().startswith(("doi:", "https://doi.org/", "http://doi.org/", "10.")) and (
        m := _DOI.search(value)
    ):
        doi = m.group(1).rstrip(".,;)")
        if a := _ARXIV_DOI.match(doi):
            return Source("arxiv", a.group(1))
        return Source("doi", doi)
    parsed = urlparse(value)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return Source("url", value)
    raise SourceError(
        "That doesn't look like an arXiv ID (e.g. 1706.03762), a DOI (e.g. 10.1145/…) or a link."
    )


def _client(timeout: float = 30) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=timeout,
        verify=ssl_context(),
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
    )


# --------------------------------------------------------------------------- arXiv

ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV_NS = "{http://arxiv.org/schemas/atom}"


def _clean(text: str | None) -> str | None:
    if text is None:
        return None
    return re.sub(r"\s+", " ", text).strip() or None


def parse_arxiv_atom(xml_text: str, arxiv_id: str) -> Metadata:
    root = ET.fromstring(xml_text)
    entry = root.find(f"{ATOM}entry")
    if entry is None or entry.find(f"{ATOM}title") is None:
        raise SourceError(f"arXiv has no paper with ID {arxiv_id}.")
    published = entry.findtext(f"{ATOM}published") or ""
    return Metadata(
        title=_clean(entry.findtext(f"{ATOM}title")),
        authors=[
            name
            for a in entry.findall(f"{ATOM}author")
            if (name := _clean(a.findtext(f"{ATOM}name")))
        ],
        abstract=_clean(entry.findtext(f"{ATOM}summary")),
        year=int(published[:4]) if published[:4].isdigit() else None,
        venue=_clean(entry.findtext(f"{ARXIV_NS}journal_ref")) or "arXiv",
        doi=_clean(entry.findtext(f"{ARXIV_NS}doi")),
        arxiv_id=arxiv_id,
        pdf_url=f"https://arxiv.org/pdf/{arxiv_id}",
    )


async def arxiv_metadata(arxiv_id: str) -> Metadata:
    async with _client() as client:
        try:
            resp = await client.get(
                "https://export.arxiv.org/api/query", params={"id_list": arxiv_id}
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise SourceError(f"Could not reach arXiv ({type(exc).__name__}).") from exc
    return parse_arxiv_atom(resp.text, arxiv_id)


# --------------------------------------------------------------------------- DOI (Crossref)


def parse_crossref(message: dict[str, object], doi: str) -> Metadata:
    def first(key: str) -> str | None:
        value = message.get(key)
        if isinstance(value, list) and value:
            return _clean(str(value[0]))
        return None

    authors = []
    raw_authors = message.get("author")
    for a in raw_authors if isinstance(raw_authors, list) else []:
        if isinstance(a, dict):
            name = " ".join(p for p in (a.get("given"), a.get("family")) if p) or a.get("name")
            if name:
                authors.append(str(name))

    year = None
    issued = message.get("issued")
    if isinstance(issued, dict):
        parts = issued.get("date-parts") or [[None]]
        if parts and parts[0] and isinstance(parts[0][0], int):
            year = parts[0][0]

    abstract = message.get("abstract")
    if isinstance(abstract, str):
        abstract = _clean(re.sub(r"<[^>]+>", " ", abstract))

    pdf_url = None
    links = message.get("link")
    for link in links if isinstance(links, list) else []:
        if isinstance(link, dict) and link.get("content-type") == "application/pdf":
            pdf_url = str(link.get("URL"))
            break

    return Metadata(
        title=first("title"),
        authors=authors,
        abstract=abstract if isinstance(abstract, str) else None,
        year=year,
        venue=first("container-title"),
        doi=doi,
        pdf_url=pdf_url,
    )


async def doi_metadata(doi: str) -> Metadata:
    async with _client() as client:
        try:
            resp = await client.get(f"https://api.crossref.org/works/{doi}")
        except httpx.HTTPError as exc:
            raise SourceError(f"Could not reach Crossref ({type(exc).__name__}).") from exc
    if resp.status_code == 404:
        raise SourceError(f"No paper found for DOI {doi}.")
    if resp.status_code >= 400:
        raise SourceError(f"Crossref returned HTTP {resp.status_code} for DOI {doi}.")
    return parse_crossref(resp.json().get("message", {}), doi)


# --------------------------------------------------------------------------- downloads


def check_public_url(url: str) -> None:
    """Refuse links to this machine or the local network (SSRF protection)."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise SourceError("Only http(s) links can be imported.")
    try:
        infos = socket.getaddrinfo(parsed.hostname, None)
    except socket.gaierror as exc:
        raise SourceError(f"Could not find the website {parsed.hostname}.") from exc
    for info in infos:
        addr = ipaddress.ip_address(info[4][0])
        if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved:
            raise SourceError("Links to this computer or your local network cannot be imported.")


async def download_pdf(url: str, max_bytes: int) -> bytes:
    check_public_url(url)
    async with _client(timeout=60) as client:
        try:
            async with client.stream("GET", url) as resp:
                if resp.status_code in (401, 402, 403):
                    raise SourceError(
                        "The PDF is behind a paywall or login. Download it yourself and upload it."
                    )
                if resp.status_code >= 400:
                    raise SourceError(f"Download failed (HTTP {resp.status_code}).")
                data = bytearray()
                async for part in resp.aiter_bytes():
                    data.extend(part)
                    if len(data) > max_bytes:
                        raise SourceError(f"The PDF is larger than {max_bytes // 1_000_000} MB.")
        except httpx.HTTPError as exc:
            raise SourceError(f"Download failed ({type(exc).__name__}).") from exc
    if not bytes(data[:1024]).lstrip().startswith(b"%PDF"):
        raise SourceError(
            "The link did not return a PDF (it may be a web page). "
            "Download the PDF yourself and upload it."
        )
    return bytes(data)
