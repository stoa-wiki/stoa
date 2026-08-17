"""auth: auth_audit_log — append-only auth event log

Revision ID: 0019
Revises: 0018

Additive + non-breaking. A new table via CREATE TABLE IF NOT EXISTS — MUST be idempotent because a
fresh DB gets this table from Base.metadata.create_all on the 0001 path, so this migration then
no-ops on it (same pattern as 0015/0017/0018). Index names match SQLAlchemy's auto-generated
ix_auth_audit_log_actor_id / ix_auth_audit_log_created_at (the two index=True columns) so the
create_all and migration paths converge. Append-only accountability log: token mint/revoke, OAuth
client register/disable, consent grant/revoke, grant add/remove, identity link/merge, login — NEVER
a raw token (redacted descriptor only). actor_id uses ON DELETE SET NULL so deleting an identity
preserves the historical audit trail (the event still happened) without dangling a FK.
"""
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE IF NOT EXISTS auth_audit_log (
        id UUID PRIMARY KEY,
        actor_id UUID REFERENCES identities(id) ON DELETE SET NULL,
        event VARCHAR(60) NOT NULL,
        detail TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
    );
    CREATE INDEX IF NOT EXISTS ix_auth_audit_log_actor_id ON auth_audit_log(actor_id);
    CREATE INDEX IF NOT EXISTS ix_auth_audit_log_created_at ON auth_audit_log(created_at);
    """)


def downgrade() -> None:
    op.execute("""
    DROP TABLE IF EXISTS auth_audit_log;
    """)
