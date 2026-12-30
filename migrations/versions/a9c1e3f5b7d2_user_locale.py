"""users.locale

Revision ID: a9c1e3f5b7d2
Revises: b8e2d4f6a1c3
Create Date: 2026-12-30

Language of the site version a user last used; their emails follow it.
Idempotent: added only if missing.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "a9c1e3f5b7d2"
down_revision = "b8e2d4f6a1c3"
branch_labels = None
depends_on = None


def _column_exists(table_name, column_name):
    insp = inspect(op.get_bind())
    if table_name not in insp.get_table_names():
        return True  # nothing to alter; create_all() builds the table
    return column_name in [col["name"] for col in insp.get_columns(table_name)]


def upgrade():
    if not _column_exists("users", "locale"):
        with op.batch_alter_table("users", schema=None) as batch_op:
            batch_op.add_column(sa.Column("locale", sa.String(5), nullable=True))


def downgrade():
    insp = inspect(op.get_bind())
    if "users" in insp.get_table_names() and "locale" in [c["name"] for c in insp.get_columns("users")]:
        with op.batch_alter_table("users", schema=None) as batch_op:
            batch_op.drop_column("locale")
