"""paper_slug_aliases

Revision ID: e7b3c1d9a5f2
Revises: dfb775c05ea9
Create Date: 2026-12-10

Renaming a project now renames its /p/<slug>; the old slug is kept here so
printed QR codes and shared links redirect to the new one.
Idempotent: created only if missing (create_all() may have built it).
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "e7b3c1d9a5f2"
down_revision = "dfb775c05ea9"
branch_labels = None
depends_on = None


def upgrade():
    if "paper_slug_aliases" in inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "paper_slug_aliases",
        sa.Column("slug", sa.String(length=250), primary_key=True),
        sa.Column("paper_id", sa.Integer(), sa.ForeignKey("papers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_paper_slug_aliases_paper_id", "paper_slug_aliases", ["paper_id"])


def downgrade():
    if "paper_slug_aliases" in inspect(op.get_bind()).get_table_names():
        op.drop_index("ix_paper_slug_aliases_paper_id", table_name="paper_slug_aliases")
        op.drop_table("paper_slug_aliases")
