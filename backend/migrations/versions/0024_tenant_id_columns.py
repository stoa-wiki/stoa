"""inert tenant_id on the 12 brain_id-scoped tables — the scale-ready row-scope shape

Revision ID: 0024
Revises: 0023
Create Date: 2026-07-16

Adds a nullable, denormalized, indexed `tenant_id UUID` to every brain-scoped child table so a
row-level-security policy can later filter ONE indexed column with no join. The column is INERT
by default: nothing reads or writes it, and it defaults NULL in single-user/none-mode, so behavior
is byte-identical. The actual RLS policies + accounts/roles are DEFERRED to an optional multi-user
deployment layer — this migration only lays the column + index down.

Idempotent (ADD COLUMN / CREATE INDEX IF NOT EXISTS), matching the recent-migration pattern: a fresh
DB gets these columns from Base.metadata.create_all (the models declare them) and an existing DB gets
them here — the two paths converge, and the migration can be re-run safely.
"""
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

# The 12 brain_id-scoped child tables. Brain itself carries owner_id (the human owner); a brain's
# row-scope is derived from that — child rows carry it denormalized so RLS never joins back.
_TABLES = (
    "sources", "chunks", "nodes", "edges", "claims",
    "pages", "page_links", "maintenance_jobs", "ingest_jobs", "events",
    "brain_grants", "favorites",
)


def upgrade() -> None:
    for t in _TABLES:
        op.execute(f"ALTER TABLE {t} ADD COLUMN IF NOT EXISTS tenant_id UUID")
        op.execute(f"CREATE INDEX IF NOT EXISTS ix_{t}_tenant_id ON {t} (tenant_id)")


def downgrade() -> None:
    for t in _TABLES:
        op.execute(f"DROP INDEX IF EXISTS ix_{t}_tenant_id")
        op.execute(f"ALTER TABLE {t} DROP COLUMN IF EXISTS tenant_id")
