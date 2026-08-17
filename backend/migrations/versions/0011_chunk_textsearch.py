"""chunks full-text search: generated tsvector column + GIN index (hybrid retrieval)

Revision ID: 0011
Revises: 0010
Create Date: 2026-06-27

Adds a native-Postgres full-text-search seed arm. All core Postgres (to_tsvector / tsvector / GIN)
— zero CREATE EXTENSION — so it is byte-identical on local Docker Postgres and Aurora (which does
not allowlist pg_search/BM25 extensions). The column is GENERATED ALWAYS AS … STORED, so existing
rows backfill automatically with no application code.
"""
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: a fresh DB gets the column from Base.metadata.create_all() (migration 0001 path);
    # an existing deployed DB gets it here. Generated column → automatic backfill of all chunks.
    op.execute(
        "ALTER TABLE chunks ADD COLUMN IF NOT EXISTS textsearch tsvector "
        "GENERATED ALWAYS AS (to_tsvector('english', text)) STORED"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS chunks_textsearch_idx ON chunks USING GIN (textsearch)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS chunks_textsearch_idx")
    op.execute("ALTER TABLE chunks DROP COLUMN IF EXISTS textsearch")
