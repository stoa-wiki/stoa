"""add description column to sources

Revision ID: 0008
Revises: 0007
Create Date: 2026-06-23
"""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: a fresh DB gets this from Base.metadata.create_all() (migration 0001).
    op.execute("ALTER TABLE sources ADD COLUMN IF NOT EXISTS description TEXT NOT NULL DEFAULT ''")


def downgrade() -> None:
    op.execute("ALTER TABLE sources DROP COLUMN IF EXISTS description")
