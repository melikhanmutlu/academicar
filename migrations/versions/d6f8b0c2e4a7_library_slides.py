"""library_slides table

Revision ID: d6f8b0c2e4a7
Revises: c5e7a9b1d3f6
Create Date: 2026-12-30

A person's own slide library (talk_library.py).
Idempotent: create_all() may have built the table already.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "d6f8b0c2e4a7"
down_revision = "c5e7a9b1d3f6"
branch_labels = None
depends_on = None


def upgrade():
    tables = inspect(op.get_bind()).get_table_names()
    if "library_slides" in tables or "users" not in tables:
        return
    op.create_table(
        "library_slides",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("slide", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_library_slides_user_id", "library_slides", ["user_id"])


def downgrade():
    if "library_slides" in inspect(op.get_bind()).get_table_names():
        op.drop_table("library_slides")
