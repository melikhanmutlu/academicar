"""talk_templates table

Revision ID: d4f6a8c0e2b3
Revises: b2d4f6a8c0e1
Create Date: 2027-01-01

PowerPoint templates of a person's institution (talk_templates.py).
Idempotent: create_all() may have built the table already.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "d4f6a8c0e2b3"
down_revision = "b2d4f6a8c0e1"
branch_labels = None
depends_on = None


def upgrade():
    if "talk_templates" in inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "talk_templates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("file", sa.String(120), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("brand", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_talk_templates_user_id", "talk_templates", ["user_id"])
    op.create_index("ix_talk_templates_state", "talk_templates", ["state"])


def downgrade():
    if "talk_templates" in inspect(op.get_bind()).get_table_names():
        op.drop_table("talk_templates")
