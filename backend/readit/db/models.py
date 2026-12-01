"""Database models (see TECHNICAL_DESIGN.md section 4).

Milestone 1: profiles, provider settings, task models, usage, budget.
Milestone 2: papers, sections, chunks, embeddings, jobs.
Dive-node and note tables arrive in later milestones.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Timestamped:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )


class Profile(Timestamped, Base):
    """A reader. In single-user mode there is exactly one, with no password (ACC-1)."""

    __tablename__ = "profile"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    reading_level: Mapped[str] = mapped_column(String(20), default="new")
    interests: Mapped[list[str]] = mapped_column(JSON, default=list)
    onboarded: Mapped[bool] = mapped_column(Boolean, default=False)


class ProviderCredential(Timestamped, Base):
    """Saved settings for one AI provider (LLM-4). The API key is encrypted."""

    __tablename__ = "provider_credential"

    provider: Mapped[str] = mapped_column(String(40), primary_key=True)
    api_key_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    base_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)


class TaskModel(Timestamped, Base):
    """Which provider/model handles a task for a profile (LLM-2)."""

    __tablename__ = "task_model"

    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profile.id", ondelete="CASCADE"), primary_key=True
    )
    task: Mapped[str] = mapped_column(String(30), primary_key=True)
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(200))
    fallback_to_local: Mapped[bool] = mapped_column(Boolean, default=True)


class LLMUsage(Base):
    """One AI call: tokens, cost and latency (LLM-8). Never stores prompt text."""

    __tablename__ = "llm_usage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    profile_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    paper_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    task: Mapped[str] = mapped_column(String(30))
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(200))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 5), nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Budget(Base):
    """Optional monthly cloud spending limit per profile (LLM-8)."""

    __tablename__ = "budget"

    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profile.id", ondelete="CASCADE"), primary_key=True
    )
    monthly_limit_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)


# --------------------------------------------------------------------------- milestone 2

# Untyped-dimension vector on Postgres (pgvector), JSON list on SQLite (tests).
Embedding = VECTOR().with_variant(JSON(), "sqlite")


class PaperStatus:
    QUEUED = "queued"
    FETCHING = "fetching"
    PARSING = "parsing"
    EMBEDDING = "embedding"
    CHECKING = "checking"
    READY = "ready"
    FAILED = "failed"

    ACTIVE = (QUEUED, FETCHING, PARSING, EMBEDDING, CHECKING)


class Paper(Timestamped, Base):
    __tablename__ = "paper"
    __table_args__ = (
        UniqueConstraint("profile_id", "sha256", name="uq_paper_profile_sha"),
        Index("ix_paper_profile_created", "profile_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profile.id", ondelete="CASCADE"))
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    authors: Mapped[list[str]] = mapped_column(JSON, default=list)
    abstract: Mapped[str | None] = mapped_column(Text, nullable=True)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    venue: Mapped[str | None] = mapped_column(Text, nullable=True)
    doi: Mapped[str | None] = mapped_column(String(200), nullable=True)
    arxiv_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source: Mapped[str] = mapped_column(String(20), default="upload")  # upload | arxiv | doi
    source_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)  # set after fetch
    pdf_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default=PaperStatus.QUEUED)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    parser: Mapped[str | None] = mapped_column(String(20), nullable=True)
    domain_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    in_scope: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    domain_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    local_only: Mapped[bool] = mapped_column(Boolean, default=False)
    reading_status: Mapped[str] = mapped_column(String(20), default="to_read")
    progress: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)


class Section(Base):
    __tablename__ = "section"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    paper_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("paper.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    heading: Mapped[str] = mapped_column(Text)
    level: Mapped[int] = mapped_column(SmallInteger, default=1)
    page_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_end: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Chunk(Base):
    """A searchable piece of a paper. Postgres also has a generated `tsv` column (migration)."""

    __tablename__ = "chunk"
    __table_args__ = (Index("ix_chunk_paper_ordinal", "paper_id", "ordinal"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    paper_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("paper.id", ondelete="CASCADE"))
    section_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("section.id", ondelete="CASCADE"), nullable=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20), default="text")  # text|equation|figure|table
    text: Mapped[str] = mapped_column(Text)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bbox: Mapped[list[float] | None] = mapped_column(JSON, nullable=True)  # [x, y, w, h]
    token_count: Mapped[int] = mapped_column(Integer, default=0)


class EmbeddingModel(Base):
    __tablename__ = "embedding_model"
    __table_args__ = (UniqueConstraint("provider", "model", name="uq_embedding_model"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(200))
    dim: Mapped[int] = mapped_column(Integer)


class ChunkEmbedding(Base):
    __tablename__ = "chunk_embedding"

    chunk_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chunk.id", ondelete="CASCADE"), primary_key=True
    )
    model_id: Mapped[int] = mapped_column(
        ForeignKey("embedding_model.id", ondelete="CASCADE"), primary_key=True
    )
    embedding: Mapped[list[float]] = mapped_column(Embedding)


class Job(Timestamped, Base):
    """Progress of a background job, shown in the Library (ING-5)."""

    __tablename__ = "job"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    paper_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("paper.id", ondelete="CASCADE"), nullable=True, index=True
    )
    kind: Mapped[str] = mapped_column(String(30))  # ingest
    state: Mapped[str] = mapped_column(String(20), default="queued")  # queued|running|done|failed
    step: Mapped[str | None] = mapped_column(String(30), nullable=True)
    pct: Mapped[int] = mapped_column(SmallInteger, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


# --------------------------------------------------------------------------- reader: question trees


class Anchor(Base):
    """What the reader selected in the PDF: a passage of text or an area (figure, table)."""

    __tablename__ = "anchor"
    __table_args__ = (Index("ix_anchor_paper", "profile_id", "paper_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profile.id", ondelete="CASCADE"))
    paper_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("paper.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(10))  # text | area
    page: Mapped[int] = mapped_column(Integer)  # 1-based
    # Boxes as fractions of the page size: [[x, y, w, h], ...], so they fit any zoom level.
    rects: Mapped[list[list[float]]] = mapped_column(JSON, default=list)
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class QANode(Base):
    """One question and its answer.

    relation = "root"     first question about an anchor (starts a thread)
             = "followup" asked below the parent, in the same column
             = "branch"   asked from the parent answer's "+", in a new column to the right
    """

    __tablename__ = "qa_node"
    __table_args__ = (Index("ix_qa_node_paper", "profile_id", "paper_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profile.id", ondelete="CASCADE"))
    paper_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("paper.id", ondelete="CASCADE"))
    anchor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("anchor.id", ondelete="CASCADE"))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("qa_node.id", ondelete="CASCADE"), nullable=True, index=True
    )
    relation: Mapped[str] = mapped_column(String(10))
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(12), default="answering")  # answering|done|error
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    pages: Mapped[list[int]] = mapped_column(JSON, default=list)  # pages the answer drew on
    provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# --------------------------------------------------------------------------- discover feed


class AppSetting(Base):
    """Small JSON settings by key (e.g. "discovery": followed organisations, feeds, categories)."""

    __tablename__ = "app_setting"

    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )


class DiscoveredItem(Base):
    """A paper or research post found by the Discover feed. The PDF is only fetched on import."""

    __tablename__ = "discovered_item"
    __table_args__ = (
        Index("ix_discovered_published", "published_at"),
        Index("ix_discovered_arxiv", "arxiv_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    key: Mapped[str] = mapped_column(String(300), unique=True)  # arxiv:<id> | doi:<doi> | url:<url>
    kind: Mapped[str] = mapped_column(String(10), default="paper")  # paper | post
    title: Mapped[str] = mapped_column(Text)
    authors: Mapped[list[str]] = mapped_column(JSON, default=list)
    orgs: Mapped[list[str]] = mapped_column(JSON, default=list)
    abstract: Mapped[str | None] = mapped_column(Text, nullable=True)
    arxiv_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    doi: Mapped[str | None] = mapped_column(String(200), nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)  # landing page
    pdf_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    categories: Mapped[list[str]] = mapped_column(JSON, default=list)
    sources: Mapped[list[str]] = mapped_column(JSON, default=list)
    upvotes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )


class DiscoveryRun(Base):
    """One refresh of one source, for the status line and troubleshooting."""

    __tablename__ = "discovery_run"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(80))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    found: Mapped[int] = mapped_column(Integer, default=0)
    new: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
