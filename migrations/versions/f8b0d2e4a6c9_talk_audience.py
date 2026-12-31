"""talk_sessions, talk_guests, talk_replies tables and talk_live.join_key

Revision ID: f8b0d2e4a6c9
Revises: a1c3e5f7b9d2
Create Date: 2026-12-31

What the audience sends during a talk (talk_audience.py).
Idempotent: create_all() may have built the tables already.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "f8b0d2e4a6c9"
down_revision = "a1c3e5f7b9d2"
branch_labels = None
depends_on = None


def upgrade():
    found = inspect(op.get_bind())
    tables = found.get_table_names()
    if "talk_live" in tables and "join_key" not in {column["name"] for column in found.get_columns("talk_live")}:
        op.add_column("talk_live", sa.Column("join_key", sa.String(12), nullable=True))
        op.create_index("ix_talk_live_join_key", "talk_live", ["join_key"], unique=True)
    if "project_attachments" not in tables:
        return
    if "talk_sessions" not in tables:
        op.create_table(
            "talk_sessions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("attachment_id", sa.Integer(), sa.ForeignKey("project_attachments.id", ondelete="CASCADE"), nullable=False),
            sa.Column("started_at", sa.DateTime(), nullable=False),
            sa.Column("seen_at", sa.DateTime(), nullable=False),
            sa.Column("ended_at", sa.DateTime(), nullable=True),
            sa.Column("now", sa.JSON(), nullable=True),
            sa.Column("questions", sa.JSON(), nullable=True),
        )
        op.create_index("ix_talk_sessions_attachment_id", "talk_sessions", ["attachment_id"])
    if "talk_guests" not in tables:
        op.create_table(
            "talk_guests",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("session_id", sa.Integer(), sa.ForeignKey("talk_sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("token", sa.String(64), nullable=False),
            sa.Column("joined_at", sa.DateTime(), nullable=False),
            sa.Column("models", sa.JSON(), nullable=True),
            sa.UniqueConstraint("session_id", "token", name="uq_talk_guests_session_token"),
        )
        op.create_index("ix_talk_guests_session_id", "talk_guests", ["session_id"])
    if "talk_replies" not in tables:
        op.create_table(
            "talk_replies",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("session_id", sa.Integer(), sa.ForeignKey("talk_sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("guest_id", sa.Integer(), sa.ForeignKey("talk_guests.id", ondelete="CASCADE"), nullable=False),
            sa.Column("qid", sa.String(16), nullable=True),
            sa.Column("choice", sa.Integer(), nullable=True),
            sa.Column("text", sa.String(300), nullable=True),
            sa.Column("state", sa.String(8), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("guest_id", "qid", name="uq_talk_replies_guest_qid"),
        )
        op.create_index("ix_talk_replies_session_id", "talk_replies", ["session_id"])


def downgrade():
    found = inspect(op.get_bind())
    for table in ("talk_replies", "talk_guests", "talk_sessions"):
        if table in found.get_table_names():
            op.drop_table(table)
    if "join_key" in {column["name"] for column in found.get_columns("talk_live")}:
        op.drop_index("ix_talk_live_join_key", "talk_live")
        op.drop_column("talk_live", "join_key")
