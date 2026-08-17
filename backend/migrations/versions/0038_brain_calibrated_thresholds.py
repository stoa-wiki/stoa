"""brain.calibrated_thresholds — per-embedder threshold auto-calibration store.

Revision ID: 0038
Revises: 0037
Create Date: 2026-08-13

Adds one ADDITIVE, NULL-safe JSONB column to `brains`:
  * calibrated_thresholds — the semantic-cosine knobs {suggest_sim, high_sim,
    contradiction_max_distance, separable} auto-derived for a brain's PINNED embedder (cosine geometry
    is per-embedder). NULL = fall back to global Settings — so existing brains + the default Titan user
    are byte-identical (zero regression). Set best-effort at brain creation; re-derived (never trusted)
    on bundle import. See stoa.calibration.

IDEMPOTENT (ADD COLUMN IF NOT EXISTS), matching the established pattern (0030/0037): on a FRESH DB,
0001_initial already ran Base.metadata.create_all from the live metadata (the ORM declares this column),
so this migration no-ops; on an OLDER deployed DB it actually adds it. test_migrations.py +
test_migration_0038.py assert the create_all ↔ migration convergence.
"""
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE brains ADD COLUMN IF NOT EXISTS calibrated_thresholds JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE brains DROP COLUMN IF EXISTS calibrated_thresholds")
