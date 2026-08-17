"""message.sources — persist the ASSISTANT turn's provenance for reopened threads

Revision ID: 0029
Revises: 0028

Additive + non-breaking: `sources` is a nullable JSONB column on `messages` that stores the assistant
turn's SourceProvenance list ({n, source_id, source_title, brain_name, brain_id, stoa_url}). NULL for
user turns AND legacy rows (pre-0029), so existing transcripts render exactly as before (prose with
inert [n]); only NEW assistant turns carry clickable provenance. Display-only deep-links to the
caller's own already-visibility-scoped content — no RLS/tenancy change. Idempotent ADD COLUMN IF NOT
EXISTS (a fresh DB gets this from Base.metadata.create_all on the 0001 path) — mirrors 0016/0028.
"""
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE messages ADD COLUMN IF NOT EXISTS sources JSONB;
    """)


def downgrade() -> None:
    op.execute("""
    ALTER TABLE messages DROP COLUMN IF EXISTS sources;
    """)
