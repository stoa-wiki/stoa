"""add sources.added_by_id — per-user attribution

Revision ID: 0023
Revises: 0022
Create Date: 2026-07-16
"""
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: fresh DBs get the column from Base.metadata.create_all() (model declares it).
    op.execute("ALTER TABLE sources ADD COLUMN IF NOT EXISTS added_by_id UUID "
               "REFERENCES identities(id) ON DELETE SET NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_sources_added_by_id ON sources (added_by_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_sources_added_by_id")
    op.execute("ALTER TABLE sources DROP COLUMN IF EXISTS added_by_id")
