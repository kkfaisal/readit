"""Reader question trees: anchors (selections) and Q&A nodes.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-01
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "anchor",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "profile_id", sa.Uuid(), sa.ForeignKey("profile.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "paper_id", sa.Uuid(), sa.ForeignKey("paper.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column("rects", sa.JSON(), nullable=False),
        sa.Column("quote", sa.Text()),
        sa.Column("image_path", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_anchor_paper", "anchor", ["profile_id", "paper_id"])
    op.create_table(
        "qa_node",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "profile_id", sa.Uuid(), sa.ForeignKey("profile.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "paper_id", sa.Uuid(), sa.ForeignKey("paper.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "anchor_id", sa.Uuid(), sa.ForeignKey("anchor.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("parent_id", sa.Uuid(), sa.ForeignKey("qa_node.id", ondelete="CASCADE")),
        sa.Column("relation", sa.String(10), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(12), nullable=False, server_default="answering"),
        sa.Column("error", sa.Text()),
        sa.Column("pages", sa.JSON(), nullable=False),
        sa.Column("provider", sa.String(40)),
        sa.Column("model", sa.String(200)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_qa_node_paper", "qa_node", ["profile_id", "paper_id"])
    op.create_index("ix_qa_node_parent_id", "qa_node", ["parent_id"])


def downgrade() -> None:
    op.drop_table("qa_node")
    op.drop_table("anchor")
