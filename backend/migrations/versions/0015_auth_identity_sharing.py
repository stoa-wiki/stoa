"""auth: identities, brain_grants, api_tokens, brains.owner_id (dormant seam)

Revision ID: 0015
Revises: 0014

Additive + dormant: owner_id is NULLABLE (NULL = local/no-auth), so existing brains and the whole
no-auth flow are unaffected. Idempotent CREATE ... IF NOT EXISTS / ADD COLUMN IF NOT EXISTS (a fresh
DB gets these from Base.metadata.create_all on the 0001 path).
"""
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE IF NOT EXISTS identities (
        id UUID PRIMARY KEY,
        subject VARCHAR(255) NOT NULL UNIQUE,
        email VARCHAR(320) NOT NULL DEFAULT '',
        display_name VARCHAR(200) NOT NULL DEFAULT '',
        is_owner BOOLEAN NOT NULL DEFAULT FALSE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE UNIQUE INDEX IF NOT EXISTS uq_identities_single_owner ON identities (is_owner) WHERE is_owner = true;
    CREATE TABLE IF NOT EXISTS brain_grants (
        id UUID PRIMARY KEY,
        brain_id UUID NOT NULL REFERENCES brains(id) ON DELETE CASCADE,
        identity_id UUID NOT NULL REFERENCES identities(id) ON DELETE CASCADE,
        role VARCHAR(10) NOT NULL DEFAULT 'read',
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        CONSTRAINT uq_grant_brain_identity UNIQUE (brain_id, identity_id)
    );
    CREATE INDEX IF NOT EXISTS ix_brain_grants_brain_id ON brain_grants(brain_id);
    CREATE INDEX IF NOT EXISTS ix_brain_grants_identity_id ON brain_grants(identity_id);
    CREATE TABLE IF NOT EXISTS api_tokens (
        id UUID PRIMARY KEY,
        identity_id UUID NOT NULL REFERENCES identities(id) ON DELETE CASCADE,
        token_hash VARCHAR(64) NOT NULL UNIQUE,
        prefix VARCHAR(20) NOT NULL DEFAULT 'stoa_pat',
        last4 VARCHAR(8) NOT NULL DEFAULT '',
        name VARCHAR(120) NOT NULL DEFAULT '',
        scope VARCHAR(10) NOT NULL DEFAULT 'read',
        brain_scope UUID,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        last_used_at TIMESTAMPTZ,
        expires_at TIMESTAMPTZ,
        revoked_at TIMESTAMPTZ
    );
    CREATE INDEX IF NOT EXISTS ix_api_tokens_identity_id ON api_tokens(identity_id);
    ALTER TABLE brains ADD COLUMN IF NOT EXISTS owner_id UUID REFERENCES identities(id) ON DELETE SET NULL;
    CREATE INDEX IF NOT EXISTS ix_brains_owner_id ON brains(owner_id);
    """)


def downgrade() -> None:
    op.execute("""
    DROP INDEX IF EXISTS uq_identities_single_owner;
    ALTER TABLE brains DROP COLUMN IF EXISTS owner_id;
    DROP TABLE IF EXISTS api_tokens;
    DROP TABLE IF EXISTS brain_grants;
    DROP TABLE IF EXISTS identities;
    """)
