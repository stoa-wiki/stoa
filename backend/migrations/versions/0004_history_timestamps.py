"""add entity-history timestamps: claims.created_at/superseded_at, edges.created_at

Revision ID: 0004
Revises: 0003
Create Date: 2026-06-22
"""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent (migration 0001 runs Base.metadata.create_all() on a fresh DB, which already
    # emits these columns from the models). ADD COLUMN IF NOT EXISTS keeps this clean whether
    # the columns are already present or not. Backfill created_at to now() for existing rows.
    op.execute("ALTER TABLE claims ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now()")
    op.execute("ALTER TABLE claims ADD COLUMN IF NOT EXISTS superseded_at TIMESTAMPTZ")
    op.execute("ALTER TABLE edges ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now()")


def downgrade() -> None:
    op.execute("ALTER TABLE edges DROP COLUMN IF EXISTS created_at")
    op.execute("ALTER TABLE claims DROP COLUMN IF EXISTS superseded_at")
    op.execute("ALTER TABLE claims DROP COLUMN IF EXISTS created_at")
