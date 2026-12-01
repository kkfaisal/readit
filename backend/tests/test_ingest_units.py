"""Sources, parsers and chunking (no database)."""

from pathlib import Path

import pytest

from readit.parsers.base import Block, ParsedDoc, ParsedSection
from readit.parsers.grobid import parse_tei
from readit.parsers.pdfium import _heading, parse_with_pdfium
from readit.services.ingest import sources
from readit.services.ingest.chunking import chunk_document
from readit.services.ingest.domain import parse_domain_json
from tests.pdfs import make_pdf

FIXTURES = Path(__file__).parent / "fixtures"


# --------------------------------------------------------------------------- sources


@pytest.mark.parametrize(
    ("text", "kind", "ref"),
    [
        ("1706.03762", "arxiv", "1706.03762"),
        ("arXiv:1706.03762v5", "arxiv", "1706.03762v5"),
        ("https://arxiv.org/abs/2106.09685", "arxiv", "2106.09685"),
        ("https://arxiv.org/pdf/2106.09685v2.pdf", "arxiv", "2106.09685v2"),
        ("hep-th/9901001", "arxiv", "hep-th/9901001"),
        ("10.1145/3292500.3330701", "doi", "10.1145/3292500.3330701"),
        ("doi:10.1038/nature14539", "doi", "10.1038/nature14539"),
        ("https://doi.org/10.1038/nature14539", "doi", "10.1038/nature14539"),
        ("https://doi.org/10.48550/arXiv.1706.03762", "arxiv", "1706.03762"),
        ("https://example.org/paper.pdf", "url", "https://example.org/paper.pdf"),
    ],
)
def test_parse_source(text: str, kind: str, ref: str) -> None:
    src = sources.parse_source(text)
    assert (src.kind, src.ref) == (kind, ref)


@pytest.mark.parametrize("text", ["", "hello world", "ftp://x/y.pdf"])
def test_parse_source_rejects(text: str) -> None:
    with pytest.raises(sources.SourceError):
        sources.parse_source(text)


def test_parse_arxiv_atom() -> None:
    meta = sources.parse_arxiv_atom((FIXTURES / "arxiv.atom.xml").read_text(), "1706.03762")
    assert meta.title == "Attention Is All You Need"
    assert meta.authors == ["Ashish Vaswani", "Noam Shazeer"]
    assert meta.year == 2017 and meta.doi == "10.5555/test.doi"
    assert meta.abstract and meta.abstract.startswith("The dominant")
    assert meta.pdf_url == "https://arxiv.org/pdf/1706.03762"


def test_parse_arxiv_atom_missing() -> None:
    empty = '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
    with pytest.raises(sources.SourceError, match="no paper"):
        sources.parse_arxiv_atom(empty, "9999.99999")


def test_parse_crossref() -> None:
    meta = sources.parse_crossref(
        {
            "title": ["Deep learning"],
            "author": [{"given": "Yann", "family": "LeCun"}, {"name": "Consortium"}],
            "issued": {"date-parts": [[2015, 5]]},
            "container-title": ["Nature"],
            "abstract": "<jats:p>Deep learning allows <jats:i>models</jats:i>.</jats:p>",
            "link": [{"URL": "https://x.test/a.pdf", "content-type": "application/pdf"}],
        },
        "10.1038/nature14539",
    )
    assert meta.title == "Deep learning" and meta.year == 2015 and meta.venue == "Nature"
    assert meta.authors == ["Yann LeCun", "Consortium"]
    assert meta.abstract == "Deep learning allows models ."
    assert meta.pdf_url == "https://x.test/a.pdf"


@pytest.mark.parametrize(
    "url", ["http://localhost/a.pdf", "http://127.0.0.1:8080/x", "http://10.0.0.5/a"]
)
def test_private_urls_blocked(url: str) -> None:
    with pytest.raises(sources.SourceError, match="local network"):
        sources.check_public_url(url)


# --------------------------------------------------------------------------- parsers


def test_parse_tei() -> None:
    doc = parse_tei((FIXTURES / "grobid.tei.xml").read_text(), page_count=5)
    assert doc.title == "Attention Is a Test"
    assert doc.authors == ["Ada Lovelace", "Alan Turing"]
    assert doc.abstract == "We propose a model built only on attention."
    headings = [s.heading for s in doc.sections]
    assert headings == [
        "Abstract", "1 Introduction", "3.2 Scaled Dot-Product Attention", "Figures and tables"
    ]  # fmt: skip
    intro = doc.sections[1]
    assert intro.blocks[0].page == 1 and intro.blocks[0].bbox == [72.0, 200.0, 450.0, 80.0]
    assert intro.blocks[1].page == 2  # coords taken from the <s> element
    method = doc.sections[2]
    assert method.level == 2 and method.blocks[0].kind == "equation"
    kinds = [b.kind for b in doc.sections[3].blocks]
    assert kinds == ["figure", "table"]
    assert doc.sections[3].blocks[1].text == "Table 2: BLEU scores on translation."


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("1 Introduction", ("1 Introduction", 1)),
        ("3.2. Scaled Dot-Product Attention", ("3.2 Scaled Dot-Product Attention", 2)),
        ("ABSTRACT", ("Abstract", 1)),
        ("References", ("References", 1)),
        ("II. Related Work", ("Related Work", 1)),
        ("2017 was a big year for attention models and we explain why in detail here", None),
        ("We train the model.", None),
    ],
)
def test_pdfium_heading(line: str, expected: tuple[str, int] | None) -> None:
    assert _heading(line) == expected


def test_parse_with_pdfium() -> None:
    doc = parse_with_pdfium(make_pdf())
    assert doc.parser == "pdfium" and doc.page_count == 2
    assert doc.title == "Test Paper"  # from PDF metadata
    headings = [s.heading for s in doc.sections]
    assert headings == ["Beginning", "Abstract", "1 Introduction", "2 Method", "3 Results"]
    assert "References" not in headings  # bibliography skipped
    assert doc.abstract and "attention mechanisms" in doc.abstract
    results = doc.sections[-1]
    assert all(b.page == 2 for b in results.blocks)


# --------------------------------------------------------------------------- chunking


def _doc(*sections: ParsedSection) -> ParsedDoc:
    return ParsedDoc(parser="test", sections=list(sections))


def test_chunks_respect_size_overlap_and_sections() -> None:
    words = " ".join(f"w{i}" for i in range(600))
    doc = _doc(
        ParsedSection("1 Intro", 1, [Block("text", words, 1)]),
        ParsedSection("2 Next", 1, [Block("text", "short section text", 3)]),
    )
    chunks = chunk_document(doc, target_tokens=133)  # ~100 words per chunk
    intro = [c for c in chunks if c.section_index == 0]
    assert len(intro) >= 6
    assert all(len(c.text.split()) <= 100 + 15 for c in intro)
    # 15% overlap: the next chunk starts with the tail of the previous one
    assert intro[1].text.split()[:15] == intro[0].text.split()[-15:]
    assert chunks[-1].section_index == 1 and chunks[-1].text == "short section text"
    assert chunks[-1].page == 3


def test_non_text_blocks_are_own_chunks_and_references_skipped() -> None:
    doc = _doc(
        ParsedSection("Method", 1, [
            Block("text", "before the formula", 1),
            Block("equation", "E = mc^2", 1, [1, 2, 3, 4]),
            Block("text", "after the formula", 2),
        ]),
        ParsedSection("References", 1, [Block("text", "[1] A cited paper", 9)]),
    )  # fmt: skip
    chunks = chunk_document(doc)
    assert [(c.kind, c.text) for c in chunks] == [
        ("text", "before the formula"),
        ("equation", "E = mc^2"),
        ("text", "after the formula"),
    ]
    assert chunks[1].bbox == [1, 2, 3, 4]


def test_domain_json_parsing() -> None:
    r = parse_domain_json('Sure! {"in_scope": true, "score": 1.7, "reason": "ML paper"}')
    assert r and r.in_scope and r.score == 1.0 and r.reason == "ML paper"
    assert parse_domain_json("no json here") is None
    assert parse_domain_json('{"score": 0.2}') is None
