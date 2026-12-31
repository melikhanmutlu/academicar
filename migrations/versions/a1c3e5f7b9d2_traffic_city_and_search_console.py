"""page_views.city and search_console_days

Revision ID: a1c3e5f7b9d2
Revises: e7a9c1d3f5b8
Create Date: 2026-12-31

City of a page view (DB-IP lite, geoip.py) and daily Search Console totals
for the admin Traffic page. Idempotent: create_all() may have built them.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "a1c3e5f7b9d2"
down_revision = "e7a9c1d3f5b8"
branch_labels = None
depends_on = None


def upgrade():
    inspector = inspect(op.get_bind())
    tables = inspector.get_table_names()
    if "page_views" in tables and "city" not in {c["name"] for c in inspector.get_columns("page_views")}:
        op.add_column("page_views", sa.Column("city", sa.String(80), nullable=True))
    if "search_console_days" not in tables:
        op.create_table(
            "search_console_days",
            sa.Column("day", sa.Date(), primary_key=True),
            sa.Column("clicks", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("impressions", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("position", sa.Float(), nullable=True),
            sa.Column("fetched_at", sa.DateTime(), nullable=True),
        )


def downgrade():
    inspector = inspect(op.get_bind())
    tables = inspector.get_table_names()
    if "search_console_days" in tables:
        op.drop_table("search_console_days")
    if "page_views" in tables and "city" in {c["name"] for c in inspector.get_columns("page_views")}:
        op.drop_column("page_views", "city")
