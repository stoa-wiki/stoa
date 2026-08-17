"""OAuth 2.1 authorization server tables + additive ApiToken columns.

Revision ID: 0017
Revises: 0016

Additive + non-breaking. The ApiToken alters are idempotent ADD COLUMN IF NOT EXISTS (existing PATs
default kind='pat'). The three new tables use CREATE TABLE IF NOT EXISTS — this MUST be idempotent
because a fresh DB gets these tables from Base.metadata.create_all on the 0001 path, so this
migration then no-ops on them (same pattern as 0015). Index names match SQLAlchemy's auto-generated
ix_<table>_<column> so the create_all and migration paths converge.
"""
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE api_tokens ADD COLUMN IF NOT EXISTS kind VARCHAR(20) NOT NULL DEFAULT 'pat';
    ALTER TABLE api_tokens ADD COLUMN IF NOT EXISTS client_id VARCHAR(64);
    ALTER TABLE api_tokens ADD COLUMN IF NOT EXISTS oauth_resource TEXT;
    ALTER TABLE api_tokens ADD COLUMN IF NOT EXISTS refresh_parent_id UUID REFERENCES api_tokens(id) ON DELETE CASCADE;

    CREATE TABLE IF NOT EXISTS oauth_clients (
        client_id VARCHAR(64) PRIMARY KEY,
        client_secret_hash VARCHAR(64),
        redirect_uris JSONB NOT NULL DEFAULT '[]',
        token_endpoint_auth_method VARCHAR(40) NOT NULL DEFAULT 'client_secret_post',
        grant_types JSONB NOT NULL DEFAULT '[]',
        response_types JSONB NOT NULL DEFAULT '[]',
        scope TEXT NOT NULL DEFAULT '',
        client_name VARCHAR(255) NOT NULL DEFAULT '',
        client_uri TEXT NOT NULL DEFAULT '',
        logo_uri TEXT NOT NULL DEFAULT '',
        owner_id UUID REFERENCES identities(id) ON DELETE SET NULL,
        client_id_issued_at INTEGER,
        client_secret_expires_at INTEGER,
        disabled_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE INDEX IF NOT EXISTS ix_oauth_clients_owner_id ON oauth_clients(owner_id);

    CREATE TABLE IF NOT EXISTS oauth_authorization_codes (
        code_hash VARCHAR(64) PRIMARY KEY,
        client_id VARCHAR(64) NOT NULL REFERENCES oauth_clients(client_id) ON DELETE CASCADE,
        owner_id UUID REFERENCES identities(id) ON DELETE CASCADE,
        redirect_uri TEXT NOT NULL,
        scope TEXT NOT NULL DEFAULT '',
        resource TEXT,
        code_challenge TEXT NOT NULL,
        code_challenge_method VARCHAR(10) NOT NULL DEFAULT 'S256',
        expires_at TIMESTAMPTZ NOT NULL,
        consumed_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE INDEX IF NOT EXISTS ix_oauth_authorization_codes_client_id ON oauth_authorization_codes(client_id);

    CREATE TABLE IF NOT EXISTS oauth_consents (
        id UUID PRIMARY KEY,
        owner_id UUID NOT NULL REFERENCES identities(id) ON DELETE CASCADE,
        client_id VARCHAR(64) NOT NULL REFERENCES oauth_clients(client_id) ON DELETE CASCADE,
        scope TEXT NOT NULL DEFAULT '',
        granted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        revoked_at TIMESTAMPTZ,
        CONSTRAINT uq_consent_owner_client UNIQUE (owner_id, client_id)
    );
    CREATE INDEX IF NOT EXISTS ix_oauth_consents_owner_id ON oauth_consents(owner_id);
    CREATE INDEX IF NOT EXISTS ix_oauth_consents_client_id ON oauth_consents(client_id);
    """)


def downgrade() -> None:
    op.execute("""
    DROP TABLE IF EXISTS oauth_consents;
    DROP TABLE IF EXISTS oauth_authorization_codes;
    DROP TABLE IF EXISTS oauth_clients;
    ALTER TABLE api_tokens DROP COLUMN IF EXISTS refresh_parent_id;
    ALTER TABLE api_tokens DROP COLUMN IF EXISTS oauth_resource;
    ALTER TABLE api_tokens DROP COLUMN IF EXISTS client_id;
    ALTER TABLE api_tokens DROP COLUMN IF EXISTS kind;
    """)
