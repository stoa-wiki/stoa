"""instance_settings.google_api_key — persist the Google (Gemini) BYO key

Revision ID: 0040
Revises: 0039
Create Date: 2026-08-15

Idempotent ADD COLUMN IF NOT EXISTS (core Postgres — Aurora-safe, byte-identical local↔cloud),
mirroring the sibling openai_api_key/anthropic_api_key columns (TEXT NOT NULL DEFAULT '' — empty
string = unset, falls back to env). A fresh DB gets this from Base.metadata.create_all (the model
declares it — migration 0001 path); an existing DB gets it here. No data migration.
"""
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE instance_settings ADD COLUMN IF NOT EXISTS google_api_key TEXT "
               "NOT NULL DEFAULT ''")


def downgrade() -> None:
    op.execute("ALTER TABLE instance_settings DROP COLUMN IF EXISTS google_api_key")
