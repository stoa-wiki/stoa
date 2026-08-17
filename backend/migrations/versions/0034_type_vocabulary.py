"""The self-building type/relation vocabulary — a REVERSIBLE MAPPING LAYER.

Revision ID: 0034
Revises: 0033
Create Date: 2026-08-12

Adds four additive, brain-scoped tables + two additive node/edge FK columns:

  * entity_type            — canonical entity-type vocabulary entries (Person, Organization, …); a
                             reversible `merged_into_id` alias chain; `usage_count`; an embedding; optional
                             schema.org/wikidata hints for clean RDF export (F4).
  * relation_type          — same shape PLUS `domain_type_ids`/`range_type_ids` (endpoint-type signal, F2).
  * type_merge_suggestion  — the human-review QUEUE (semantic look-alikes the canonicalizer will NOT
                             auto-merge; F3's Health-tab card reads it).
  * type_merge             — the applied-merge LEDGER (lossless reversal record + mechanical audit trail).
  * nodes.canonical_type_id      → entity_type.id   (keep the raw `nodes.type`; NEVER overwritten)
  * edges.canonical_relation_id  → relation_type.id (keep the raw `edges.relation`)

ADDITIVE + NULL-safe: the FK columns are nullable, so a single-user upgrade is non-breaking and legacy
rows keep working (the raw label stays the source of truth; the canonical FK backfills lazily on the next
ingest — native-from-day-one, no data migration). Every brain-scoped table carries the same inert nullable
`tenant_id` seam (NULL + no RLS in OSS; the Tier-3 discriminator only in the managed edition).

IDEMPOTENT (CREATE TABLE / ADD COLUMN / CREATE INDEX ... IF NOT EXISTS), matching the established pattern
(0024/0033): on a FRESH DB, `0001_initial` already ran `Base.metadata.create_all` from the live metadata
(so these objects exist and this migration no-ops); on an OLDER deployed DB it actually creates them. The
two paths converge — `test_migrations.py` asserts model == migration column-for-column. `status` columns
are portable VARCHAR (documented value sets), NOT native pg ENUMs — the house convention for every status
column in the engine, keeping the idempotent ADD pattern + create_all convergence simple.
"""
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── entity_type ────────────────────────────────────────────────────────────────────────────────
    op.execute("""
        CREATE TABLE IF NOT EXISTS entity_type (
            id UUID PRIMARY KEY,
            brain_id UUID NOT NULL REFERENCES brains(id) ON DELETE CASCADE,
            tenant_id UUID,
            canonical_label VARCHAR(200) NOT NULL,
            definition TEXT DEFAULT '',
            status VARCHAR(20) NOT NULL DEFAULT 'proposed',
            merged_into_id UUID REFERENCES entity_type(id) ON DELETE SET NULL,
            usage_count INTEGER NOT NULL DEFAULT 0,
            embedding vector,
            aliases JSONB DEFAULT '[]'::jsonb,
            schema_org_type TEXT,
            wikidata_qid TEXT,
            created_at TIMESTAMPTZ DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_entity_type_brain_id ON entity_type (brain_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_entity_type_tenant_id ON entity_type (tenant_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_entity_type_merged_into_id ON entity_type (merged_into_id)")

    # ── relation_type (+ endpoint-type arrays) ──────────────────────────────────────────────────────
    op.execute("""
        CREATE TABLE IF NOT EXISTS relation_type (
            id UUID PRIMARY KEY,
            brain_id UUID NOT NULL REFERENCES brains(id) ON DELETE CASCADE,
            tenant_id UUID,
            canonical_label VARCHAR(200) NOT NULL,
            definition TEXT DEFAULT '',
            status VARCHAR(20) NOT NULL DEFAULT 'proposed',
            merged_into_id UUID REFERENCES relation_type(id) ON DELETE SET NULL,
            usage_count INTEGER NOT NULL DEFAULT 0,
            embedding vector,
            aliases JSONB DEFAULT '[]'::jsonb,
            schema_org_type TEXT,
            wikidata_qid TEXT,
            domain_type_ids UUID[],
            range_type_ids UUID[],
            created_at TIMESTAMPTZ DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_relation_type_brain_id ON relation_type (brain_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_relation_type_tenant_id ON relation_type (tenant_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_relation_type_merged_into_id ON relation_type (merged_into_id)")

    # ── type_merge_suggestion (the review queue) ────────────────────────────────────────────────────
    op.execute("""
        CREATE TABLE IF NOT EXISTS type_merge_suggestion (
            id UUID PRIMARY KEY,
            brain_id UUID NOT NULL REFERENCES brains(id) ON DELETE CASCADE,
            tenant_id UUID,
            kind VARCHAR(10) NOT NULL DEFAULT 'entity',
            source_type_id UUID NOT NULL,
            target_type_id UUID NOT NULL,
            similarity DOUBLE PRECISION NOT NULL DEFAULT 0,
            status VARCHAR(20) NOT NULL DEFAULT 'pending',
            created_at TIMESTAMPTZ DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_type_merge_suggestion_brain_id "
               "ON type_merge_suggestion (brain_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_type_merge_suggestion_tenant_id "
               "ON type_merge_suggestion (tenant_id)")

    # ── type_merge (the applied-merge ledger; enables lossless unmerge) ─────────────────────────────
    op.execute("""
        CREATE TABLE IF NOT EXISTS type_merge (
            id UUID PRIMARY KEY,
            brain_id UUID NOT NULL REFERENCES brains(id) ON DELETE CASCADE,
            tenant_id UUID,
            kind VARCHAR(10) NOT NULL DEFAULT 'entity',
            loser_id UUID NOT NULL,
            winner_id UUID NOT NULL,
            loser_prev_status VARCHAR(20) DEFAULT 'proposed',
            usage_count_moved INTEGER NOT NULL DEFAULT 0,
            remapped_ids JSONB DEFAULT '[]'::jsonb,
            reason TEXT DEFAULT '',
            status VARCHAR(20) NOT NULL DEFAULT 'applied',
            created_at TIMESTAMPTZ DEFAULT now(),
            reversed_at TIMESTAMPTZ
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_type_merge_brain_id ON type_merge (brain_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_type_merge_tenant_id ON type_merge (tenant_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_type_merge_loser_id ON type_merge (loser_id)")

    # ── node/edge canonical FKs (created AFTER the vocab tables they reference) ──────────────────────
    op.execute("ALTER TABLE nodes ADD COLUMN IF NOT EXISTS canonical_type_id UUID "
               "REFERENCES entity_type(id) ON DELETE SET NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_nodes_canonical_type_id ON nodes (canonical_type_id)")
    op.execute("ALTER TABLE edges ADD COLUMN IF NOT EXISTS canonical_relation_id UUID "
               "REFERENCES relation_type(id) ON DELETE SET NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_edges_canonical_relation_id "
               "ON edges (canonical_relation_id)")


def downgrade() -> None:
    # Drop the FK columns FIRST (they reference the vocab tables), then the tables.
    op.execute("ALTER TABLE edges DROP COLUMN IF EXISTS canonical_relation_id")
    op.execute("ALTER TABLE nodes DROP COLUMN IF EXISTS canonical_type_id")
    op.execute("DROP TABLE IF EXISTS type_merge")
    op.execute("DROP TABLE IF EXISTS type_merge_suggestion")
    op.execute("DROP TABLE IF EXISTS relation_type")
    op.execute("DROP TABLE IF EXISTS entity_type")
