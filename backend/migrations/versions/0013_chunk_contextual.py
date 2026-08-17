"""Contextual Retrieval: chunks.embed_text + chunks.context; regenerate textsearch over
COALESCE(embed_text, text) so the lexical arm indexes the contextual prefix too.

embed_text = context_block + clean text (what's embedded + FTS-indexed); text stays the clean,
returned/displayed body. Postgres can't ALTER a GENERATED expression in place, so the textsearch
column + its GIN index are dropped and recreated. Idempotent; a fresh DB gets the columns from
Base.metadata.create_all() (migration 0001 path)."""
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE chunks ADD COLUMN IF NOT EXISTS embed_text text")
    op.execute("ALTER TABLE chunks ADD COLUMN IF NOT EXISTS context text")
    op.execute("DROP INDEX IF EXISTS chunks_textsearch_idx")
    op.execute("ALTER TABLE chunks DROP COLUMN IF EXISTS textsearch")
    op.execute(
        "ALTER TABLE chunks ADD COLUMN textsearch tsvector "
        "GENERATED ALWAYS AS (to_tsvector('english', COALESCE(embed_text, text))) STORED")
    op.execute("CREATE INDEX IF NOT EXISTS chunks_textsearch_idx ON chunks USING GIN (textsearch)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS chunks_textsearch_idx")
    op.execute("ALTER TABLE chunks DROP COLUMN IF EXISTS textsearch")
    op.execute(
        "ALTER TABLE chunks ADD COLUMN textsearch tsvector "
        "GENERATED ALWAYS AS (to_tsvector('english', text)) STORED")
    op.execute("CREATE INDEX IF NOT EXISTS chunks_textsearch_idx ON chunks USING GIN (textsearch)")
    op.execute("ALTER TABLE chunks DROP COLUMN IF EXISTS context")
    op.execute("ALTER TABLE chunks DROP COLUMN IF EXISTS embed_text")
