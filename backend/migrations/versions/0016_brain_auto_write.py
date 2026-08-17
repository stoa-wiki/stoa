"""brain.auto_write — MCP per-brain write posture

Revision ID: 0016
Revises: 0015

Additive + non-breaking: auto_write defaults to false, so existing brains and the whole no-MCP flow
are unaffected. Idempotent ADD COLUMN IF NOT EXISTS (a fresh DB gets this from
Base.metadata.create_all on the 0001 path).
"""
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE brains ADD COLUMN IF NOT EXISTS auto_write BOOLEAN NOT NULL DEFAULT false;
    """)


def downgrade() -> None:
    op.execute("""
    ALTER TABLE brains DROP COLUMN IF EXISTS auto_write;
    """)
