"""auth: identity_logins — multi-provider account-linking map

Revision ID: 0018
Revises: 0017

Additive + non-breaking. A new table via CREATE TABLE IF NOT EXISTS — MUST be idempotent because a
fresh DB gets this table from Base.metadata.create_all on the 0001 path, so this migration then
no-ops on it (same pattern as 0015/0017). Index/constraint names match SQLAlchemy's auto-generated
ix_identity_logins_identity_id (the indexed FK) and uq_login_provider_subject so the create_all and
migration paths converge. No backfill: existing single-provider identities keep working via the
callback's legacy-subject fallback (stoa.auth.linking), so a login row is created lazily on next
login — this table starts empty and is non-breaking for every already-provisioned identity.
"""
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE IF NOT EXISTS identity_logins (
        id UUID PRIMARY KEY,
        identity_id UUID NOT NULL REFERENCES identities(id) ON DELETE CASCADE,
        provider VARCHAR(40) NOT NULL,
        subject VARCHAR(255) NOT NULL,
        email VARCHAR(320) NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        CONSTRAINT uq_login_provider_subject UNIQUE (provider, subject)
    );
    CREATE INDEX IF NOT EXISTS ix_identity_logins_identity_id ON identity_logins(identity_id);
    """)


def downgrade() -> None:
    op.execute("""
    DROP TABLE IF EXISTS identity_logins;
    """)
