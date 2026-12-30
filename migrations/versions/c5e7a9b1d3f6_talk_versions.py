"""talk_versions table

Revision ID: c5e7a9b1d3f6
Revises: b4d6f8a0c2e5
Create Date: 2026-12-30

Drafts and versions of a presentation (talk_versions.py).
Idempotent: create_all() may have built the table already.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "c5e7a9b1d3f6"
down_revision = "b4d6f8a0c2e5"
branch_labels = None
depends_on = None


def upgrade():
    tables = inspect(op.get_bind()).get_table_names()
    if "talk_versions" in tables or "project_attachments" not in tables:
        return
    op.create_table(
        "talk_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("attachment_id", sa.Integer(), sa.ForeignKey("project_attachments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("auto", sa.Boolean(), nullable=False),
        sa.Column("talk", sa.JSON(), nullable=False),
        sa.Column("saved_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_talk_versions_attachment_id", "talk_versions", ["attachment_id"])


def downgrade():
    if "talk_versions" in inspect(op.get_bind()).get_table_names():
        op.drop_table("talk_versions")
