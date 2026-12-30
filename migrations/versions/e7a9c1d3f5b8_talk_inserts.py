"""talk_inserts table

Revision ID: e7a9c1d3f5b8
Revises: d6f8b0c2e4a7
Create Date: 2026-12-30

PowerPoint files whose slides go into an existing presentation (talk_import.py).
Idempotent: create_all() may have built the table already.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "e7a9c1d3f5b8"
down_revision = "d6f8b0c2e4a7"
branch_labels = None
depends_on = None


def upgrade():
    tables = inspect(op.get_bind()).get_table_names()
    if "talk_inserts" in tables or "project_attachments" not in tables:
        return
    op.create_table(
        "talk_inserts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("attachment_id", sa.Integer(), sa.ForeignKey("project_attachments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("file", sa.String(120), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("slides", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_talk_inserts_attachment_id", "talk_inserts", ["attachment_id"])
    op.create_index("ix_talk_inserts_state", "talk_inserts", ["state"])


def downgrade():
    if "talk_inserts" in inspect(op.get_bind()).get_table_names():
        op.drop_table("talk_inserts")
