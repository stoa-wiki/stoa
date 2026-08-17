"""brain.curation_shared — maintenance (lint/prune) sharing posture

Revision ID: 0028
Revises: 0027

Additive + non-breaking: curation_shared defaults to false, so existing brains stay OWNER-ONLY for
maintenance (the safe default) and single-user behavior is byte-identical. Idempotent ADD COLUMN IF
NOT EXISTS (a fresh DB gets this from Base.metadata.create_all on the 0001 path) — mirrors 0016
(auto_write) exactly.
"""
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE brains ADD COLUMN IF NOT EXISTS curation_shared BOOLEAN NOT NULL DEFAULT false;
    """)


def downgrade() -> None:
    op.execute("""
    ALTER TABLE brains DROP COLUMN IF EXISTS curation_shared;
    """)
