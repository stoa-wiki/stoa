"""add GIN index on nodes.aliases for fast learned-alias lookup

Revision ID: 0006
Revises: 0005
Create Date: 2026-06-23

Entity resolution matches an incoming entity against learned aliases via JSONB containment
(`aliases @> '["gbx"]'`). A GIN index makes that lookup fast as a brain's node count grows.
"""
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent (matches the 0005 pattern): a fresh DB already has the nodes table from
    # Base.metadata.create_all in 0001; CREATE INDEX IF NOT EXISTS keeps this safe either way.
    op.execute("CREATE INDEX IF NOT EXISTS ix_nodes_aliases ON nodes USING gin (aliases)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_nodes_aliases")
