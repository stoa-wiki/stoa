"""inert tenant_id on brains + identities — the pre-scope tables stamped for attribution

Revision ID: 0025
Revises: 0024
Create Date: 2026-07-18

Migration 0024 laid an inert, nullable, indexed `tenant_id UUID` on the 12 brain_id-scoped CONTENT
tables. This adds the SAME column shape to `brains` and `identities` — the two tables that are read
BEFORE the row-scope is known (auth/brain lookup happens pre-scope), so they were intentionally left
out of 0024's RLS-target set. The column is stamped for attribution and scoped listing, but a
row-level-security POLICY on these two tables is FORBIDDEN — a policy that filters by scope on a
table read pre-scope would break auth. Here we add only the inert column + index.

The column is INERT in OSS: nothing reads or writes it, and it defaults NULL in single-user/none-mode,
so behavior is byte-identical.

Idempotent (ADD COLUMN / CREATE INDEX IF NOT EXISTS), matching 0024's pattern: a fresh DB gets these
columns from Base.metadata.create_all (the models declare them) and an existing DB gets them here —
the two paths converge, and the migration can be re-run safely.
"""
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

# The two PRE-SCOPE tables (read before the row-scope is known). They carry the seam for attribution
# + scoped listing, but MUST NEVER get an RLS policy — hence they were excluded from 0024's
# RLS-target set and get their inert column here instead.
_TABLES = ("brains", "identities")


def upgrade() -> None:
    for t in _TABLES:
        op.execute(f"ALTER TABLE {t} ADD COLUMN IF NOT EXISTS tenant_id UUID")
        op.execute(f"CREATE INDEX IF NOT EXISTS ix_{t}_tenant_id ON {t} (tenant_id)")


def downgrade() -> None:
    for t in _TABLES:
        op.execute(f"DROP INDEX IF EXISTS ix_{t}_tenant_id")
        op.execute(f"ALTER TABLE {t} DROP COLUMN IF EXISTS tenant_id")
