"""talk_live table

Revision ID: b4d6f8a0c2e5
Revises: a9c1e3f5b7d2
Create Date: 2026-12-30

Phone remote and audience view of a talk (talk_live.py).
Idempotent: create_all() may have built the table already.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "b4d6f8a0c2e5"
down_revision = "a9c1e3f5b7d2"
branch_labels = None
depends_on = None


def upgrade():
    tables = inspect(op.get_bind()).get_table_names()
    if "talk_live" in tables or "project_attachments" not in tables:
        return
    op.create_table(
        "talk_live",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("attachment_id", sa.Integer(), sa.ForeignKey("project_attachments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("remote_key", sa.String(40), nullable=True),
        sa.Column("remote_since", sa.DateTime(), nullable=True),
        sa.Column("phone_at", sa.DateTime(), nullable=True),
        sa.Column("screen", sa.JSON(), nullable=True),
        sa.Column("commands", sa.JSON(), nullable=True),
        sa.Column("view_key", sa.String(40), nullable=True),
        sa.Column("views", sa.JSON(), nullable=True),
    )
    for column in ("attachment_id", "remote_key", "view_key"):
        op.create_index(f"ix_talk_live_{column}", "talk_live", [column], unique=True)


def downgrade():
    if "talk_live" in inspect(op.get_bind()).get_table_names():
        op.drop_table("talk_live")
