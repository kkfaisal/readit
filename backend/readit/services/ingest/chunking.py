"""Split a parsed paper into searchable chunks (TECHNICAL_DESIGN.md §5.1).

Rules: about `target_tokens` per chunk with ~15% overlap; never cross a section
boundary; equations, figure captions and tables are their own chunks; each chunk
keeps the page (and box, when known) of its first block.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from readit.parsers.base import Block, ParsedDoc

TOKENS_PER_WORD = 1.33
SKIP_SECTIONS = {"references", "bibliography", "acknowledgements", "acknowledgments"}


@dataclass
class ChunkSpec:
    section_index: int
    kind: str
    text: str
    page: int | None
    bbox: list[float] | None
    token_count: int


def estimate_tokens(text: str) -> int:
    return max(1, round(len(text.split()) * TOKENS_PER_WORD))


def _split_long(text: str, max_words: int) -> list[str]:
    """Split a very long paragraph at sentence ends, or at word count as a last resort."""
    sentences = re.split(r"(?<=[.!?])\s+", text)
    parts: list[str] = []
    current: list[str] = []
    for sentence in sentences:
        words = sentence.split()
        if len(words) > max_words:  # one giant "sentence"
            if current:
                parts.append(" ".join(current))
                current = []
            for i in range(0, len(words), max_words):
                parts.append(" ".join(words[i : i + max_words]))
            continue
        if sum(len(s.split()) for s in current) + len(words) > max_words and current:
            parts.append(" ".join(current))
            current = []
        current.append(sentence)
    if current:
        parts.append(" ".join(current))
    return parts


def chunk_document(doc: ParsedDoc, target_tokens: int = 350) -> list[ChunkSpec]:
    target_words = max(40, int(target_tokens / TOKENS_PER_WORD))
    overlap_words = int(target_words * 0.15)
    chunks: list[ChunkSpec] = []

    for s_idx, section in enumerate(doc.sections):
        if section.heading.lower().lstrip("0123456789. ") in SKIP_SECTIONS:
            continue
        words: list[str] = []
        start: Block | None = None
        has_new = False  # words contain text not yet emitted (not just overlap)

        def emit(words: list[str], start: Block | None, s_idx: int = s_idx) -> None:
            assert start is not None
            text = " ".join(words)
            chunks.append(
                ChunkSpec(s_idx, "text", text, start.page, start.bbox, estimate_tokens(text))
            )

        for block in section.blocks:
            if block.kind != "text":
                if has_new:
                    emit(words, start)
                words, start, has_new = [], None, False  # no overlap across a figure/equation
                chunks.append(
                    ChunkSpec(
                        s_idx, block.kind, block.text, block.page, block.bbox,
                        estimate_tokens(block.text),
                    )
                )  # fmt: skip
                continue
            for piece in _split_long(block.text, target_words):
                piece_words = piece.split()
                if has_new and len(words) + len(piece_words) > target_words:
                    emit(words, start)
                    words, start, has_new = (
                        words[-overlap_words:] if overlap_words else [],
                        block,
                        False,
                    )
                if start is None:
                    start = block
                words.extend(piece_words)
                has_new = True
        if has_new:
            emit(words, start)
    return chunks
