"""add sources.staged_plan for review-before-commit

Revision ID: 0003
Revises: 0002
Create Date: 2026-06-19
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: migration 0001 runs Base.metadata.create_all(), which on a fresh DB
    # already emits this column (the model declares it). Use ADD COLUMN IF NOT EXISTS so
    # this migration applies cleanly whether or not the column is already present.
    op.execute("ALTER TABLE sources ADD COLUMN IF NOT EXISTS staged_plan JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE sources DROP COLUMN IF EXISTS staged_plan")
