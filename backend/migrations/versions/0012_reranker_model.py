"""reranker model columns: brains.reranker_model_id + instance_settings.model_reranker

Revision ID: 0012
Revises: 0011
Create Date: 2026-06-28

Idempotent ADD COLUMN IF NOT EXISTS (core Postgres — Aurora-safe, byte-identical local↔cloud).
No data migration: the reranker reads existing chunk text at retrieval time.
"""
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE brains ADD COLUMN IF NOT EXISTS reranker_model_id VARCHAR(200) "
               "NOT NULL DEFAULT ''")
    op.execute("ALTER TABLE instance_settings ADD COLUMN IF NOT EXISTS model_reranker TEXT "
               "NOT NULL DEFAULT ''")


def downgrade() -> None:
    op.execute("ALTER TABLE instance_settings DROP COLUMN IF EXISTS model_reranker")
    op.execute("ALTER TABLE brains DROP COLUMN IF EXISTS reranker_model_id")
