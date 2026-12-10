"""models.sort_index

Revision ID: a1c2e3f4b5d6
Revises: e7b3c1d9a5f2
Create Date: 2026-12-10

Editors can save the order of a project's models; the public project page
shows them in that order. Idempotent: added only if missing.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "a1c2e3f4b5d6"
down_revision = "e7b3c1d9a5f2"
branch_labels = None
depends_on = None


def _column_exists(table_name, column_name):
    insp = inspect(op.get_bind())
    if table_name not in insp.get_table_names():
        return True  # nothing to alter; create_all() builds the table
    return column_name in [col["name"] for col in insp.get_columns(table_name)]


def upgrade():
    if not _column_exists("models", "sort_index"):
        with op.batch_alter_table("models", schema=None) as batch_op:
            batch_op.add_column(sa.Column("sort_index", sa.Integer(), nullable=True))


def downgrade():
    insp = inspect(op.get_bind())
    if "models" in insp.get_table_names() and "sort_index" in [c["name"] for c in insp.get_columns("models")]:
        with op.batch_alter_table("models", schema=None) as batch_op:
            batch_op.drop_column("sort_index")
