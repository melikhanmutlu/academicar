"""talk_uses table

Revision ID: b2d4f6a8c0e1
Revises: f8b0d2e4a6c9
Create Date: 2026-12-31

Daily counts of what is done with presentations (talk_use.py).
Idempotent: create_all() may have built the table already.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "b2d4f6a8c0e1"
down_revision = "f8b0d2e4a6c9"
branch_labels = None
depends_on = None


def upgrade():
    if "talk_uses" in inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "talk_uses",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("attachment_id", sa.Integer(), nullable=False),
        sa.Column("event", sa.String(24), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.UniqueConstraint("attachment_id", "event", "day", name="uq_talk_uses_attachment_event_day"),
    )
    op.create_index("ix_talk_uses_day", "talk_uses", ["day"])


def downgrade():
    if "talk_uses" in inspect(op.get_bind()).get_table_names():
        op.drop_table("talk_uses")
