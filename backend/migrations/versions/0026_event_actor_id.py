"""add events.actor_id — query-log attribution

Revision ID: 0026
Revises: 0025
Create Date: 2026-07-22

The query-log Event was written UNATTRIBUTED — on a SHARED brain you couldn't tell WHO asked. This
adds a PLAIN, nullable `actor_id UUID` stamping the acting identity's row id. It is NOT a foreign key
(mirrors api_tokens.brain_scope's deliberate not-a-FK stance): a deleted identity must not
cascade-delete or block a historical audit row. NULL in none-mode (no real actor) or on legacy rows.

Idempotent (ADD COLUMN IF NOT EXISTS), matching the prior migrations' pattern: a fresh DB gets the
column from Base.metadata.create_all (the model declares it) and an existing DB gets it here — the
two paths converge, and the migration can be re-run safely.
"""
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Plain UUID, no REFERENCES clause (not-a-FK by design — see the module docstring).
    op.execute("ALTER TABLE events ADD COLUMN IF NOT EXISTS actor_id UUID")


def downgrade() -> None:
    op.execute("ALTER TABLE events DROP COLUMN IF EXISTS actor_id")
