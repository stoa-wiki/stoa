"""favorites — starred Library items (page/concept/source), per-owner or brain-scoped

Revision ID: 0021
Revises: 0020

Additive + non-breaking greenfield table. Idempotent CREATE TABLE / INDEX IF NOT EXISTS so a fresh
DB (Base.metadata.create_all on the 0001 path) and an existing DB converge — same pattern as
0016/0017/0020. owner_id is nullable (NULL = none-mode implicit local owner; a real uuid = an authed
identity), so favorites work in every auth mode.

Uniqueness / idempotent-toggle guard: the ORM declares UNIQUE (owner_id, brain_id, item_type,
item_ref), but Postgres treats NULLs as DISTINCT, so that composite constraint does NOT stop two
none-mode (owner_id IS NULL) rows for the same item. We therefore create TWO partial unique indexes:
one for the owner_id IS NOT NULL rows (authed) and one for owner_id IS NULL (none-mode), the latter
keyed on (brain_id, item_type, item_ref). Together they make "star once" idempotent in every mode.

The ORM-declared UniqueConstraint (uq_favorite_owner_brain_item) is created by create_all on a fresh
DB; here we ALSO ensure the two partial indexes exist (create_all does NOT emit them). On a fresh DB
the composite UNIQUE constraint is harmless alongside the NOT-NULL partial index (same columns, both
satisfied); we still add the NULL partial index that create_all can't express.
"""
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE IF NOT EXISTS favorites (
        id UUID PRIMARY KEY,
        owner_id UUID REFERENCES identities(id) ON DELETE CASCADE,
        brain_id UUID NOT NULL REFERENCES brains(id) ON DELETE CASCADE,
        item_type VARCHAR(20) NOT NULL,
        item_ref VARCHAR(500) NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE INDEX IF NOT EXISTS ix_favorites_owner_id ON favorites(owner_id);
    CREATE INDEX IF NOT EXISTS ix_favorites_brain_id ON favorites(brain_id);
    -- Idempotent-toggle guards (partial unique indexes; NULL owner needs its own since SQL NULLs
    -- are distinct under a plain composite UNIQUE):
    CREATE UNIQUE INDEX IF NOT EXISTS uq_favorite_owner_item
        ON favorites(owner_id, brain_id, item_type, item_ref)
        WHERE owner_id IS NOT NULL;
    CREATE UNIQUE INDEX IF NOT EXISTS uq_favorite_none_item
        ON favorites(brain_id, item_type, item_ref)
        WHERE owner_id IS NULL;
    """)


def downgrade() -> None:
    op.execute("""
    DROP INDEX IF EXISTS uq_favorite_none_item;
    DROP INDEX IF EXISTS uq_favorite_owner_item;
    DROP INDEX IF EXISTS ix_favorites_brain_id;
    DROP INDEX IF EXISTS ix_favorites_owner_id;
    DROP TABLE IF EXISTS favorites;
    """)
