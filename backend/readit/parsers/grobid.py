"""GROBID parser: sections, authors and figure captions from scientific PDFs (Apache-2.0)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import httpx

from readit.parsers.base import Block, BlockKind, ParsedDoc, ParsedSection

TEI = "{http://www.tei-c.org/ns/1.0}"
COORD_ELEMENTS = "head,p,s,formula,figure"


class GrobidError(RuntimeError):
    pass


def _text(el: ET.Element | None) -> str:
    if el is None:
        return ""
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip()


def _coords(el: ET.Element) -> tuple[int | None, list[float] | None]:
    """GROBID coords look like 'page,x,y,w,h;page,x,y,w,h'. Use the first box."""
    raw = el.get("coords")
    if not raw and (s := el.find(f"{TEI}s")) is not None:
        raw = s.get("coords")
    if not raw:
        return None, None
    try:
        page, x, y, w, h = (float(v) for v in raw.split(";")[0].split(","))
    except ValueError:
        return None, None
    return int(page), [round(x, 1), round(y, 1), round(w, 1), round(h, 1)]


def _heading_level(head: ET.Element) -> int:
    number = head.get("n") or ""
    return min(number.rstrip(".").count(".") + 1, 4) if number else 1


def parse_tei(xml_text: str, page_count: int = 0) -> ParsedDoc:
    root = ET.fromstring(xml_text)
    header = root.find(f"{TEI}teiHeader")
    doc = ParsedDoc(parser="grobid", page_count=page_count)
    if header is not None:
        doc.title = _text(header.find(f".//{TEI}titleStmt/{TEI}title")) or None
        for author in header.findall(f".//{TEI}sourceDesc//{TEI}analytic/{TEI}author"):
            pers = author.find(f"{TEI}persName")
            if pers is None:
                continue
            name = " ".join(
                _text(p) for p in pers if p.tag in (f"{TEI}forename", f"{TEI}surname")
            ).strip()
            if name:
                doc.authors.append(name)
        abstract_el = header.find(f".//{TEI}profileDesc/{TEI}abstract")
        if abstract_el is not None:
            paragraphs = [b for b in abstract_el.iter(f"{TEI}p")]
            blocks = []
            for p in paragraphs:
                page, bbox = _coords(p)
                if t := _text(p):
                    blocks.append(Block("text", t, page, bbox))
            doc.abstract = " ".join(b.text for b in blocks) or _text(abstract_el) or None
            if blocks:
                doc.sections.append(ParsedSection("Abstract", 1, blocks))

    body = root.find(f".//{TEI}text/{TEI}body")
    if body is not None:
        for div in body.findall(f"{TEI}div"):
            head = div.find(f"{TEI}head")
            heading = _text(head) or "Untitled section"
            if head is not None and head.get("n"):
                heading = f"{head.get('n')} {heading}"
            section = ParsedSection(heading, _heading_level(head) if head is not None else 1)
            for el in div:
                kinds: dict[str, BlockKind] = {f"{TEI}p": "text", f"{TEI}formula": "equation"}
                kind = kinds.get(el.tag)
                if kind is None:
                    continue
                if t := _text(el):
                    page, bbox = _coords(el)
                    section.blocks.append(Block(kind, t, page, bbox))
            if section.blocks:
                doc.sections.append(section)

        # Figures and tables: their captions are useful for search and explanations.
        captions = ParsedSection("Figures and tables", 1)
        for fig in root.iter(f"{TEI}figure"):
            label = _text(fig.find(f"{TEI}head"))
            desc = _text(fig.find(f"{TEI}figDesc"))
            if not desc:
                continue
            page, bbox = _coords(fig)
            fig_kind: BlockKind = "table" if fig.get("type") == "table" else "figure"
            text = f"{label}: {desc}" if label and not desc.startswith(label) else desc
            captions.blocks.append(Block(fig_kind, text, page, bbox))
        if captions.blocks:
            doc.sections.append(captions)
    return doc


async def parse_with_grobid(
    pdf: bytes, base_url: str, page_count: int, request_timeout: float = 180
) -> ParsedDoc:
    data: dict[str, str | list[str]] = {
        "consolidateHeader": "0",
        "includeRawCitations": "0",
        "teiCoordinates": COORD_ELEMENTS.split(","),
    }
    try:
        async with httpx.AsyncClient(timeout=request_timeout) as client:
            resp = await client.post(
                f"{base_url.rstrip('/')}/api/processFulltextDocument",
                files={"input": ("paper.pdf", pdf, "application/pdf")},
                data=data,
            )
    except httpx.HTTPError as exc:
        raise GrobidError(f"GROBID not reachable ({type(exc).__name__})") from exc
    if resp.status_code != 200:
        raise GrobidError(f"GROBID returned HTTP {resp.status_code}")
    try:
        return parse_tei(resp.text, page_count)
    except ET.ParseError as exc:
        raise GrobidError("GROBID returned invalid XML") from exc
