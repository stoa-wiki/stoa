"""add events.seq/prev_hash/entry_hash — the B₁ tamper/deletion-evident hash-chain

Revision ID: 0033
Revises: 0032
Create Date: 2026-08-12

A per-brain, tamper-evident SHA-256 hash-chain over the Event log (see stoa.events). This adds three
columns + a UNIQUE (brain_id, seq) index:

  * seq         — per-brain monotonic sequence (genesis 0), gap/dup-detectable.
  * prev_hash   — the prior sealed entry's entry_hash (NULL at genesis).
  * entry_hash  — sha256(canonical(seq, ts, kind, summary, prev_hash)). Deliberately NOT brain_id or
                  actor_id: the chain is already per-brain and the importer legitimately rewrites both
                  on an honest transfer, so sealing them would false-flag a transfer as tampered.

ADDITIVE + NULL-safe: all three are nullable, so upgrading an EXISTING brain is non-breaking — its
pre-migration rows keep (seq, prev_hash, entry_hash) = NULL and are treated as a defined "pre-seal"
segment by verify_chain (never a break); NEW events seal from genesis. Legacy rows are NEVER rewritten,
so a single-user upgrade is byte-safe.

The UNIQUE (brain_id, seq) is expressed as a unique INDEX (CREATE UNIQUE INDEX IF NOT EXISTS) so this
migration and Base.metadata.create_all (which declares the same-named Index) converge byte-for-byte. It
is BOTH the gap/dup detector AND the concurrency backstop: two writers racing the same seq → the loser's
INSERT raises IntegrityError instead of forking the chain. SQL treats NULLs as DISTINCT, so any number of
pre-seal legacy rows (seq NULL) coexist under it.

Idempotent (ADD COLUMN / CREATE INDEX IF NOT EXISTS), matching the prior migrations' pattern.
"""
from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE events ADD COLUMN IF NOT EXISTS seq INTEGER")
    op.execute("ALTER TABLE events ADD COLUMN IF NOT EXISTS prev_hash VARCHAR(64)")
    op.execute("ALTER TABLE events ADD COLUMN IF NOT EXISTS entry_hash VARCHAR(64)")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_events_brain_seq ON events (brain_id, seq)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_events_brain_seq")
    op.execute("ALTER TABLE events DROP COLUMN IF EXISTS entry_hash")
    op.execute("ALTER TABLE events DROP COLUMN IF EXISTS prev_hash")
    op.execute("ALTER TABLE events DROP COLUMN IF EXISTS seq")
