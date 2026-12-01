"""Validate and store PDF files on the data volume."""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

import pypdfium2 as pdfium

from readit.config import Settings


class PdfError(ValueError):
    """The file is not a usable PDF. The message is shown to the user."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_pdf(data: bytes, settings: Settings) -> int:
    """Check size, magic bytes and page count. Returns the number of pages."""
    if len(data) > settings.max_upload_mb * 1_000_000:
        raise PdfError(f"The file is larger than {settings.max_upload_mb} MB.")
    if not data[:1024].lstrip().startswith(b"%PDF"):
        raise PdfError("This file is not a PDF.")
    try:
        doc = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        if "password" in str(exc).lower():
            raise PdfError("This PDF is password-protected.") from exc
        raise PdfError("This PDF could not be opened (it may be damaged).") from exc
    try:
        pages = len(doc)
    finally:
        doc.close()
    if pages == 0:
        raise PdfError("This PDF has no pages.")
    if pages > settings.max_pages:
        raise PdfError(f"This PDF has {pages} pages; the limit is {settings.max_pages}.")
    return pages


def store_pdf(data: bytes, profile_id: uuid.UUID, settings: Settings) -> tuple[str, Path]:
    """Write the file as <pdf_dir>/<profile>/<sha256>.pdf. Returns (sha, path)."""
    digest = sha256(data)
    folder = settings.pdf_dir / str(profile_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{digest}.pdf"
    if not path.exists():
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
    return digest, path


def delete_pdf(path: str | None, settings: Settings) -> None:
    if not path:
        return
    p = Path(path).resolve()
    if settings.pdf_dir.resolve() in p.parents and p.exists():
        p.unlink()
