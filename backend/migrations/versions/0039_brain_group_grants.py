"""C3 group-based brain sharing: identities.groups snapshot + brain_group_grants table

Revision ID: 0039
Revises: 0038

TWO additive changes, all default-off:
  (a) identities gets `groups` (TEXT[], the login-time IdP/OIDC group snapshot — NOT comma-delimited,
      a group name may contain commas) + `groups_stamped_at` (TIMESTAMPTZ, set to now() on each
      snapshot write). Inert + empty for every non-group deployment.
  (b) a new `brain_group_grants` table: a share to a GROUP NAME instead of an individual identity.
      tenant_id (NULL on OSS single-tenant; the brain owner's home tenant on managed) is LOAD-BEARING
      for the tenant wall and carries NO FK (mirrors brain_grants.tenant_id). Uniqueness via TWO
      partial unique indexes because SQL treats NULLs as DISTINCT (a plain composite UNIQUE would not
      dedup NULL-tenant rows).

Idempotent (ADD COLUMN / CREATE ... IF NOT EXISTS), matching the house pattern (0015/0021/0025): a
fresh DB gets these from Base.metadata.create_all (the models declare them), an existing DB gets them
here — the two paths converge byte-for-byte and the migration can be re-run safely.
"""
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE identities ADD COLUMN IF NOT EXISTS groups TEXT[] NOT NULL DEFAULT '{}';
    ALTER TABLE identities ADD COLUMN IF NOT EXISTS groups_stamped_at TIMESTAMPTZ;
    CREATE TABLE IF NOT EXISTS brain_group_grants (
        id UUID PRIMARY KEY,
        brain_id UUID NOT NULL REFERENCES brains(id) ON DELETE CASCADE,
        tenant_id UUID,
        group_name VARCHAR(255) NOT NULL,
        role VARCHAR(10) NOT NULL DEFAULT 'read',
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE INDEX IF NOT EXISTS ix_brain_group_grants_brain_id
        ON brain_group_grants(brain_id);
    CREATE INDEX IF NOT EXISTS ix_brain_group_grants_tenant_id
        ON brain_group_grants(tenant_id);
    -- Uniqueness (partial; NULL tenant needs its own since SQL NULLs are distinct under a plain UNIQUE):
    CREATE UNIQUE INDEX IF NOT EXISTS uq_group_grant_tenant_brain_group
        ON brain_group_grants(tenant_id, brain_id, group_name)
        WHERE tenant_id IS NOT NULL;
    CREATE UNIQUE INDEX IF NOT EXISTS uq_group_grant_brain_group
        ON brain_group_grants(brain_id, group_name)
        WHERE tenant_id IS NULL;
    """)


def downgrade() -> None:
    op.execute("""
    DROP INDEX IF EXISTS uq_group_grant_brain_group;
    DROP INDEX IF EXISTS uq_group_grant_tenant_brain_group;
    DROP INDEX IF EXISTS ix_brain_group_grants_tenant_id;
    DROP INDEX IF EXISTS ix_brain_group_grants_brain_id;
    DROP TABLE IF EXISTS brain_group_grants;
    ALTER TABLE identities DROP COLUMN IF EXISTS groups_stamped_at;
    ALTER TABLE identities DROP COLUMN IF EXISTS groups;
    """)
