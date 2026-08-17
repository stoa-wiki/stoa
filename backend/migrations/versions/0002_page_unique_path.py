"""add unique constraint on pages(brain_id, path)

Revision ID: 0002
Revises: 0001
Create Date: 2026-06-19
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: migration 0001 runs Base.metadata.create_all(), which already emits
    # this constraint on a fresh DB (the model now declares it). Drop-then-create so this
    # migration applies cleanly whether or not the constraint is already present.
    op.execute("ALTER TABLE pages DROP CONSTRAINT IF EXISTS uq_pages_brain_path")
    op.create_unique_constraint("uq_pages_brain_path", "pages", ["brain_id", "path"])


def downgrade() -> None:
    op.execute("ALTER TABLE pages DROP CONSTRAINT IF EXISTS uq_pages_brain_path")
