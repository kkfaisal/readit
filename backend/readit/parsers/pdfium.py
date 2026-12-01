"""Fallback parser using pypdfium2 (Apache-2.0/BSD): page text plus heading heuristics.

Used when GROBID is turned off ("lite" mode), unreachable, or returns too little text.
"""

from __future__ import annotations

import re

import pypdfium2 as pdfium

from readit.parsers.base import Block, ParsedDoc, ParsedSection

KNOWN_HEADINGS = {
    "abstract", "introduction", "background", "related work", "method", "methods",
    "methodology", "approach", "model", "experiments", "experimental setup", "results",
    "evaluation", "discussion", "analysis", "conclusion", "conclusions", "limitations",
    "future work", "acknowledgements", "acknowledgments", "references", "bibliography",
    "appendix",
}  # fmt: skip
NUMBERED = re.compile(r"^((?:\d+\.)*\d+)\.?\s+([A-Z][^.!?]{1,80})$")
STOP_HEADINGS = {"references", "bibliography"}


def _heading(line: str) -> tuple[str, int] | None:
    text = line.strip()
    if not text or len(text) > 90:
        return None
    if m := NUMBERED.match(text):
        number, title = m.groups()
        if len(title.split()) <= 10:
            return f"{number} {title.strip()}", number.count(".") + 1
    bare = re.sub(r"^[IVX]+\.\s+", "", text).rstrip(":").strip()
    if bare.lower() in KNOWN_HEADINGS:
        return bare.title() if bare.isupper() else bare, 1
    return None


def _lines(page_text: str) -> list[str]:
    text = page_text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"-\n(?=[a-z])", "", text)  # join hyphenated line breaks
    return [ln.strip() for ln in text.split("\n")]


def parse_with_pdfium(pdf: bytes) -> ParsedDoc:
    doc = pdfium.PdfDocument(pdf)
    try:
        title = (doc.get_metadata_dict().get("Title") or "").strip() or None
        pages: list[str] = []
        for i in range(len(doc)):
            page = doc[i]
            textpage = page.get_textpage()
            pages.append(textpage.get_text_range())
            textpage.close()
            page.close()
        page_count = len(doc)
    finally:
        doc.close()

    parsed = ParsedDoc(parser="pdfium", title=title, page_count=page_count)
    current = ParsedSection("Beginning", 1)
    skipping = False  # inside the bibliography
    buffer: list[str] = []

    def flush(page_no: int) -> None:
        text = re.sub(r"\s+", " ", " ".join(buffer)).strip()
        buffer.clear()
        if len(text) >= 3 and not skipping:
            current.blocks.append(Block("text", text, page_no))

    for page_no, page_text in enumerate(pages, start=1):
        for line in _lines(page_text):
            if not line:
                flush(page_no)
                continue
            head = _heading(line)
            if head:
                flush(page_no)
                if current.blocks:
                    parsed.sections.append(current)
                current = ParsedSection(head[0], head[1])
                skipping = head[0].lower() in STOP_HEADINGS
                continue
            buffer.append(line)
            words = sum(len(b.split()) for b in buffer)
            if words >= 150 and line.endswith((".", "?", "!")):
                flush(page_no)
        flush(page_no)  # paragraphs do not span pages, so page numbers stay right
    if current.blocks:
        parsed.sections.append(current)

    if not parsed.title:
        first = next((b.text for s in parsed.sections for b in s.blocks), "")
        parsed.title = first[:200] or None
    abstract = next((s for s in parsed.sections if s.heading.lower() == "abstract"), None)
    if abstract:
        parsed.abstract = " ".join(b.text for b in abstract.blocks)[:4000]
    return parsed
