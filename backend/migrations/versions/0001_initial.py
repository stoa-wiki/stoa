"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-06-19
"""
from alembic import op

from stoa.models import Base

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    Base.metadata.create_all(op.get_bind())


def downgrade() -> None:
    Base.metadata.drop_all(op.get_bind())
    op.execute("DROP EXTENSION IF EXISTS vector")
