"""Verbatim source-span per claim + the deterministic faithfulness gate.

Revision ID: 0036
Revises: 0035
Create Date: 2026-08-12

Adds five ADDITIVE, NULL-safe columns to `claims`:
  * chunk_id        — the passage the claim was extracted from (nullable FK → chunks.id, ON DELETE SET
                      NULL, indexed ix_claims_chunk_id). SET NULL so deleting a chunk doesn't cascade a
                      claim away; the span (source_quote + offsets) still carries the provenance.
  * source_quote    — the exact verbatim substring the extractor copied from that chunk.
  * quote_start / quote_end — char offsets of the located span within Chunk.text.
  * source_verified — the faithfulness verdict (BOOLEAN, DEFAULT true): True when the quote was located
                      (exact or fuzzy), False when it could NOT be located (a likely fabrication →
                      surfaced in review, never silently dropped/trusted).

`source_verified` DEFAULT true means an existing deployment's legacy claims (which predate the gate)
import as verified — not flagged — which is the intended UX (native from day one, no backfill).

IDEMPOTENT (ADD COLUMN / CREATE INDEX IF NOT EXISTS), matching the established pattern (0031/0032/0035):
on a FRESH DB, 0001_initial already ran `Base.metadata.create_all` from the live metadata (the ORM
declares these same columns + the ix_claims_chunk_id index), so this migration no-ops; on an OLDER
deployed DB it actually adds them. test_migrations.py asserts the create_all ↔ migration convergence.
"""
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE claims ADD COLUMN IF NOT EXISTS chunk_id UUID "
               "REFERENCES chunks(id) ON DELETE SET NULL")
    op.execute("ALTER TABLE claims ADD COLUMN IF NOT EXISTS source_quote TEXT")
    op.execute("ALTER TABLE claims ADD COLUMN IF NOT EXISTS quote_start INTEGER")
    op.execute("ALTER TABLE claims ADD COLUMN IF NOT EXISTS quote_end INTEGER")
    op.execute("ALTER TABLE claims ADD COLUMN IF NOT EXISTS source_verified BOOLEAN DEFAULT true")
    op.execute("CREATE INDEX IF NOT EXISTS ix_claims_chunk_id ON claims (chunk_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_claims_chunk_id")
    op.execute("ALTER TABLE claims DROP COLUMN IF EXISTS source_verified")
    op.execute("ALTER TABLE claims DROP COLUMN IF EXISTS quote_end")
    op.execute("ALTER TABLE claims DROP COLUMN IF EXISTS quote_start")
    op.execute("ALTER TABLE claims DROP COLUMN IF EXISTS source_quote")
    op.execute("ALTER TABLE claims DROP COLUMN IF EXISTS chunk_id")
