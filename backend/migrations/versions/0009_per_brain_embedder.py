"""per-brain embedder columns + dimensionless vector columns

Revision ID: 0009
Revises: 0008
Create Date: 2026-06-26
"""
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

_TITAN = "bedrock/amazon.titan-embed-text-v2:0"


def upgrade() -> None:
    # Idempotent: a fresh DB gets all of this from Base.metadata.create_all() (migration 0001).
    op.execute("ALTER TABLE brains ADD COLUMN IF NOT EXISTS embed_model_id VARCHAR(200) NOT NULL DEFAULT ''")
    op.execute("ALTER TABLE brains ADD COLUMN IF NOT EXISTS embed_dim INTEGER")
    # Backfill existing brains: every brain so far was embedded with Titan v2 (1024-dim).
    op.execute(
        f"UPDATE brains SET embed_model_id = '{_TITAN}', embed_dim = 1024 "
        "WHERE embed_model_id IS NULL OR embed_model_id = ''"
    )
    # Vector columns -> dimensionless so brains with different embedders coexist. Existing
    # vector(1024) values cast unchanged; re-running on an already-dimensionless column is a no-op.
    for table in ("chunks", "nodes", "pages"):
        op.execute(f"ALTER TABLE {table} ALTER COLUMN embedding TYPE vector USING embedding::vector")


def downgrade() -> None:
    # Pin back to 1024 (only valid if every stored vector is 1024-dim).
    for table in ("chunks", "nodes", "pages"):
        op.execute(f"ALTER TABLE {table} ALTER COLUMN embedding TYPE vector(1024) USING embedding::vector(1024)")
    op.execute("ALTER TABLE brains DROP COLUMN IF EXISTS embed_dim")
    op.execute("ALTER TABLE brains DROP COLUMN IF EXISTS embed_model_id")
