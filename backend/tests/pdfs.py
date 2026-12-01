"""Generate small text PDFs for tests (reportlab, BSD licence, dev-only)."""

from __future__ import annotations

import io

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

LOREM = (
    "Attention lets a model weigh every word against every other word. "
    "We train the network with gradient descent on a large corpus of sentences. "
)


def make_pdf(pages: list[list[str]] | None = None, title: str = "Test Paper") -> bytes:
    """Each page is a list of lines; an empty string makes a blank line (paragraph break)."""
    if pages is None:
        pages = [
            [
                "A Tiny Study of Attention",
                "",
                "Abstract",
                "We study attention mechanisms for sequence models in machine learning.",
                "",
                "1 Introduction",
                *([LOREM[:90], LOREM[90:]] * 6),
                "",
                "2 Method",
                *([LOREM[:90], LOREM[90:]] * 6),
            ],
            [
                "3 Results",
                *([LOREM[:90], LOREM[90:]] * 4),
                "",
                "References",
                "[1] Someone. A cited paper. 2017.",
            ],
        ]
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setTitle(title)
    for lines in pages:
        y = 740
        for line in lines:
            if line:
                c.drawString(72, y, line)
            y -= 16
        c.showPage()
    c.save()
    return buf.getvalue()


def blank_pdf(pages: int = 1) -> bytes:
    return make_pdf([[""] for _ in range(pages)])
