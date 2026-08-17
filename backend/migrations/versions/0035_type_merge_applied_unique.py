"""Red-team FIX 2 backstop: at most ONE applied merge ledger row per loser.

Revision ID: 0035
Revises: 0034
Create Date: 2026-08-12

Adds a PARTIAL UNIQUE index on `type_merge (loser_id) WHERE status='applied'` — the DB backstop for the
concurrent double-merge race (the re-attack on the Wave-2 vocab merge). `apply_type_merge` now takes the
per-brain advisory lock FIRST and re-reads the loser fresh under it, so a second concurrent same-brain
merge blocks, sees the loser already merged, and refuses. This index is the belt-and-suspenders guarantee
(mirrors B₁'s UNIQUE `(brain_id, seq)` on events): even absent the advisory lock (a non-Postgres backend,
or a future code path that bypasses `apply_type_merge`), a second `applied` ledger row for the same loser
raises IntegrityError instead of silently double-merging + moving usage_count twice + defeating the
already-merged refusal — which would break the "reversible, lossless, 1:1 reversal ledger" invariant.

`reversed` rows are EXCLUDED (partial `WHERE status='applied'`), so a legitimate merge→unmerge→re-merge
cycle still inserts a fresh `applied` row without colliding with the now-`reversed` prior one.

IDEMPOTENT (CREATE UNIQUE INDEX IF NOT EXISTS), matching the established pattern (0021/0033): on a FRESH
DB, `0001_initial` already ran `Base.metadata.create_all` from the live metadata (the ORM declares the
same-named partial index via `postgresql_where`), so this migration no-ops; on an OLDER deployed DB it
actually creates it. The two paths converge — `test_migrations.py` asserts model == migration.
"""
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_type_merge_applied_loser "
        "ON type_merge (loser_id) WHERE status = 'applied'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_type_merge_applied_loser")
