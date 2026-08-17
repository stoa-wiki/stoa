"""usage_events — the engine-owned token-based usage feed

The metering foundation moves INTO the OSS engine: one token-based `usage_events` table both editions
record into + read from (a free self-hoster via the engine's default local sink; a paid tenant via the
managed tenant-attributed sink — the SAME table, walled Tier-3 by the managed edition). `tenant_id` is
inert (NULL, no RLS) in OSS and the Tier-3 discriminator in managed.

Additive + non-breaking: a brand-new table only. Idempotent (CREATE TABLE / INDEX IF NOT EXISTS) so a
fresh DB that already got the table from `Base.metadata.create_all` (the 0001 baseline path) is a no-op,
and the down cleanly drops it. Mirrors the `UsageEvent` model in stoa/usage_models.py column-for-column.
"""
from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE IF NOT EXISTS usage_events (
        id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id     UUID,
        brain_id      UUID,
        identity_id   UUID,
        task          VARCHAR(40)  NOT NULL,
        input_tokens  INTEGER      NOT NULL DEFAULT 0,
        output_tokens INTEGER      NOT NULL DEFAULT 0,
        model_id      VARCHAR(200),
        units         INTEGER      NOT NULL DEFAULT 0,
        created_at    TIMESTAMPTZ  DEFAULT now()
    );
    """)
    # tenant_id single-column index (the model's index=True) + the accumulator's hot composite shape.
    op.execute("CREATE INDEX IF NOT EXISTS ix_usage_events_tenant_id "
               "ON usage_events (tenant_id);")
    op.execute("CREATE INDEX IF NOT EXISTS ix_usage_events_tenant_identity_created "
               "ON usage_events (tenant_id, identity_id, created_at);")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS usage_events;")
