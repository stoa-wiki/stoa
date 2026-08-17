"""Bitemporal-lite valid-time on `claims`.

Revision ID: 0037
Revises: 0036
Create Date: 2026-08-12

Adds three ADDITIVE, NULL-safe columns to `claims`:
  * valid_from      — timestamptz, the real-world start the claim is valid (NULL = open/unknown start).
  * valid_to        — timestamptz, the real-world end (NULL = open/ongoing/unknown-end).
  * valid_precision — text, the stated granularity (year|month|day|datetime) driving interval expansion.

Emitted EXPLICIT-ONLY by extraction (never inferred); NULL for the vast majority of claims + all legacy
rows → the reconcile CONTRADICTS branch degrades to today's supersede (byte-identical). Deliberately NO
range type and NO GiST exclusion constraint: multi-valued attributes legitimately overlap, so overlap
MUST be legal. NO transaction-time / system-versioned columns (deferred).

IDEMPOTENT (ADD COLUMN IF NOT EXISTS), matching the established pattern (0031/0032/0035/0036): on a
FRESH DB, 0001_initial already ran `Base.metadata.create_all` from the live metadata (the ORM declares
these same columns), so this migration no-ops; on an OLDER deployed DB it actually adds them.
test_migrations.py asserts the create_all ↔ migration convergence.
"""
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE claims ADD COLUMN IF NOT EXISTS valid_from TIMESTAMPTZ")
    op.execute("ALTER TABLE claims ADD COLUMN IF NOT EXISTS valid_to TIMESTAMPTZ")
    op.execute("ALTER TABLE claims ADD COLUMN IF NOT EXISTS valid_precision TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE claims DROP COLUMN IF EXISTS valid_precision")
    op.execute("ALTER TABLE claims DROP COLUMN IF EXISTS valid_to")
    op.execute("ALTER TABLE claims DROP COLUMN IF EXISTS valid_from")
