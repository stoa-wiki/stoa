"""brain.models_shared — per-stage model-editing sharing posture

Revision ID: 0030
Revises: 0029

Additive + non-breaking: models_shared defaults to false, so existing brains stay OWNER-ONLY for
per-stage model editing (the safe default) and single-user behavior is byte-identical. Idempotent ADD
COLUMN IF NOT EXISTS (a fresh DB gets this from Base.metadata.create_all on the 0001 path) — mirrors 0028
(curation_shared) exactly.
"""
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE brains ADD COLUMN IF NOT EXISTS models_shared BOOLEAN NOT NULL DEFAULT false;
    """)


def downgrade() -> None:
    op.execute("""
    ALTER TABLE brains DROP COLUMN IF EXISTS models_shared;
    """)
