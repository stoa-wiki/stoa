"""api_tokens.family_id — refresh-token family for RFC 6819 revoke-on-replay

Revision ID: 0020
Revises: 0019

Additive + non-breaking: family_id is nullable, so existing PATs (and every already-issued OAuth
token) keep working with family_id NULL. Idempotent ADD COLUMN IF NOT EXISTS + CREATE INDEX IF NOT
EXISTS (a fresh DB gets both from Base.metadata.create_all on the 0001 path, so this migration then
no-ops on it — same convergence pattern as 0016/0017). The index name matches SQLAlchemy's
auto-generated ix_api_tokens_family_id (the index=True column) so the create_all and migration paths
converge. family_id ties a refresh+access lineage to ONE original grant so a detected refresh replay
can revoke the whole family in a single UPDATE.
"""
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE api_tokens ADD COLUMN IF NOT EXISTS family_id UUID;
    CREATE INDEX IF NOT EXISTS ix_api_tokens_family_id ON api_tokens(family_id);
    """)


def downgrade() -> None:
    op.execute("""
    DROP INDEX IF EXISTS ix_api_tokens_family_id;
    ALTER TABLE api_tokens DROP COLUMN IF EXISTS family_id;
    """)
