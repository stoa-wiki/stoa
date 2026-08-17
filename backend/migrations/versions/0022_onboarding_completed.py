"""onboarding_completed — the first-run walkthrough flag (server-side)

Revision ID: 0022
Revises: 0021

Additive + non-breaking. Idempotent ADD COLUMN IF NOT EXISTS so a fresh DB (Base.metadata.create_all
on the 0001 path) and an existing DB converge — same pattern as 0014/0016. The flag lives on BOTH
identity (per-person, auth on) and instance_settings (per-instance, auth off), so onboarding state is
tracked server-side in every auth mode and survives a localStorage clear / new browser / new device.
Defaults false so every existing install correctly re-shows onboarding once (they never saw it), then
records completion server-side thereafter.
"""
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE identities ADD COLUMN IF NOT EXISTS onboarding_completed "
        "BOOLEAN NOT NULL DEFAULT false"
    )
    op.execute(
        "ALTER TABLE instance_settings ADD COLUMN IF NOT EXISTS onboarding_completed "
        "BOOLEAN NOT NULL DEFAULT false"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE instance_settings DROP COLUMN IF EXISTS onboarding_completed")
    op.execute("ALTER TABLE identities DROP COLUMN IF EXISTS onboarding_completed")
