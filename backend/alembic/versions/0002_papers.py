"""Papers, sections, chunks, embeddings, jobs.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-01
"""

from __future__ import annotations

import sqlalchemy as sa
from pgvector.sqlalchemy import VECTOR

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def _ts() -> list[sa.Column]:  # type: ignore[type-arg]
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade() -> None:
    pg = op.get_bind().dialect.name == "postgresql"
    vector_type = VECTOR() if pg else sa.JSON()

    op.create_table(
        "paper",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "profile_id", sa.Uuid(), sa.ForeignKey("profile.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("title", sa.Text()),
        sa.Column("authors", sa.JSON(), nullable=False),
        sa.Column("abstract", sa.Text()),
        sa.Column("year", sa.Integer()),
        sa.Column("venue", sa.Text()),
        sa.Column("doi", sa.String(200)),
        sa.Column("arxiv_id", sa.String(40)),
        sa.Column("source", sa.String(20), nullable=False, server_default="upload"),
        sa.Column("source_ref", sa.Text()),
        sa.Column("sha256", sa.String(64)),
        sa.Column("pdf_path", sa.Text()),
        sa.Column("page_count", sa.Integer()),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("error", sa.Text()),
        sa.Column("parser", sa.String(20)),
        sa.Column("domain_score", sa.Float()),
        sa.Column("in_scope", sa.Boolean()),
        sa.Column("domain_reason", sa.Text()),
        sa.Column("local_only", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("reading_status", sa.String(20), nullable=False, server_default="to_read"),
        sa.Column("progress", sa.JSON()),
        sa.Column("tags", sa.JSON(), nullable=False),
        *_ts(),
        sa.UniqueConstraint("profile_id", "sha256", name="uq_paper_profile_sha"),
    )
    op.create_index("ix_paper_profile_created", "paper", ["profile_id", "created_at"])

    op.create_table(
        "section",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "paper_id", sa.Uuid(), sa.ForeignKey("paper.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("heading", sa.Text(), nullable=False),
        sa.Column("level", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column("page_start", sa.Integer()),
        sa.Column("page_end", sa.Integer()),
    )
    op.create_index("ix_section_paper_id", "section", ["paper_id"])

    op.create_table(
        "chunk",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "paper_id", sa.Uuid(), sa.ForeignKey("paper.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("section_id", sa.Uuid(), sa.ForeignKey("section.id", ondelete="CASCADE")),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False, server_default="text"),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("page", sa.Integer()),
        sa.Column("bbox", sa.JSON()),
        sa.Column("token_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_chunk_paper_ordinal", "chunk", ["paper_id", "ordinal"])
    if pg:
        op.execute(
            "ALTER TABLE chunk ADD COLUMN tsv tsvector "
            "GENERATED ALWAYS AS (to_tsvector('english', text)) STORED"
        )
        op.execute("CREATE INDEX ix_chunk_tsv ON chunk USING gin (tsv)")

    op.create_table(
        "embedding_model",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("dim", sa.Integer(), nullable=False),
        sa.UniqueConstraint("provider", "model", name="uq_embedding_model"),
    )
    op.create_table(
        "chunk_embedding",
        sa.Column(
            "chunk_id", sa.Uuid(), sa.ForeignKey("chunk.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column(
            "model_id",
            sa.Integer(),
            sa.ForeignKey("embedding_model.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("embedding", vector_type, nullable=False),
    )
    # Per-model HNSW indexes are created when a model is first used (services/embeddings.py).

    op.create_table(
        "job",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("paper_id", sa.Uuid(), sa.ForeignKey("paper.id", ondelete="CASCADE")),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("state", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("step", sa.String(30)),
        sa.Column("pct", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text()),
        *_ts(),
    )
    op.create_index("ix_job_paper_id", "job", ["paper_id"])


def downgrade() -> None:
    op.drop_table("job")
    op.drop_table("chunk_embedding")
    op.drop_table("embedding_model")
    op.drop_table("chunk")
    op.drop_table("section")
    op.drop_table("paper")
