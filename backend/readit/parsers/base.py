"""Common result type for PDF parsers (OSS-9: parsers are plug-in points)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

BlockKind = Literal["text", "equation", "figure", "table"]


@dataclass
class Block:
    kind: BlockKind
    text: str
    page: int | None = None  # 1-based
    bbox: list[float] | None = None  # [x, y, w, h] in PDF points, top-left origin


@dataclass
class ParsedSection:
    heading: str
    level: int = 1
    blocks: list[Block] = field(default_factory=list)

    @property
    def pages(self) -> tuple[int | None, int | None]:
        pages = [b.page for b in self.blocks if b.page is not None]
        return (min(pages), max(pages)) if pages else (None, None)


@dataclass
class ParsedDoc:
    parser: str
    title: str | None = None
    authors: list[str] = field(default_factory=list)
    abstract: str | None = None
    sections: list[ParsedSection] = field(default_factory=list)
    page_count: int = 0

    @property
    def text_chars(self) -> int:
        return sum(len(b.text) for s in self.sections for b in s.blocks)
