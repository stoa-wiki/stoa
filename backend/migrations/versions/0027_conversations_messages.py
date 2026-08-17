"""conversations + messages — Layer-1 lightweight per-chat threads

Revision ID: 0027
Revises: 0026
Create Date: 2026-07-23

stoa's chat was single-conversation. Layer-1 adds two greenfield, brain-scoped tables so the app
can show a threads-history sidebar and carry earlier turns of THIS conversation forward:
  - conversations — one chat thread in a brain (title + a bounded LLM-maintained working_context
    scratchpad, populated by a later task);
  - messages      — one turn (user | assistant) within a conversation.

Both carry the inert, nullable, denormalized, indexed tenant_id/owner_id row-scope seam every
brain-scoped row carries (NULL in single-user/none-mode → behavior is byte-identical). brain_id is
denormalized on messages so retrieval/RLS never joins back through conversations. A message's
owner_id is a PLAIN UUID (not a FK — mirrors events.actor_id): it's owned via its conversation, and a
deleted identity must not cascade or block a historical turn. Deleting a conversation CASCADE-drops
its messages; deleting a brain CASCADE-drops both.

Idempotent (CREATE TABLE / INDEX IF NOT EXISTS), matching 0005/0021: migration 0001 runs
Base.metadata.create_all() on a fresh DB, which already emits these tables from the models — the two
paths converge, and this migration re-runs safely.
"""
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS conversations (
            id UUID PRIMARY KEY,
            brain_id UUID NOT NULL REFERENCES brains(id) ON DELETE CASCADE,
            tenant_id UUID,
            owner_id UUID REFERENCES identities(id) ON DELETE SET NULL,
            title VARCHAR(300) NOT NULL DEFAULT '',
            working_context TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_conversations_brain_id ON conversations (brain_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_conversations_tenant_id ON conversations (tenant_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_conversations_owner_id ON conversations (owner_id)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id UUID PRIMARY KEY,
            conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            brain_id UUID NOT NULL REFERENCES brains(id) ON DELETE CASCADE,
            tenant_id UUID,
            owner_id UUID,
            role VARCHAR(12) NOT NULL,
            text TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_messages_conversation_id ON messages (conversation_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_messages_brain_id ON messages (brain_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_messages_tenant_id ON messages (tenant_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_messages_owner_id ON messages (owner_id)")


def downgrade() -> None:
    # messages first — it FK-references conversations.
    op.execute("DROP TABLE IF EXISTS messages")
    op.execute("DROP TABLE IF EXISTS conversations")
