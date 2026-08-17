"""document that sources.content_type now carries the ingest-inferred genre

Revision ID: 0014
Revises: 0013
Create Date: 2026-06-29

No schema change is strictly required — content_type exists since 0001. This is an idempotent
safety-net (a DB missing the column gets it) and records that ingest repurposes the column to hold
the document genre (transcript|email|spec|summary|narrative|chat|reference|other).
"""
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE sources ADD COLUMN IF NOT EXISTS content_type VARCHAR(100) NOT NULL DEFAULT ''")


def downgrade() -> None:
    # No-op: content_type predates the genre repurpose (migration 0001 created it); only its meaning changed.
    pass
