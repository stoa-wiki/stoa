"""add ingest_jobs for background ingestion progress tracking

Revision ID: 0005
Revises: 0004
Create Date: 2026-06-22
"""
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: migration 0001 runs Base.metadata.create_all() on a fresh DB, which already
    # emits this table from the model. CREATE TABLE / INDEX IF NOT EXISTS keeps this clean
    # whether or not the table is already present.
    op.execute("""
        CREATE TABLE IF NOT EXISTS ingest_jobs (
            id UUID PRIMARY KEY,
            brain_id UUID NOT NULL REFERENCES brains(id) ON DELETE CASCADE,
            source_id UUID REFERENCES sources(id) ON DELETE SET NULL,
            kind VARCHAR(20) NOT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'pending',
            stage VARCHAR(40) NOT NULL DEFAULT '',
            step_i INTEGER NOT NULL DEFAULT 0,
            step_n INTEGER NOT NULL DEFAULT 0,
            detail TEXT NOT NULL DEFAULT '',
            result JSONB,
            error_detail TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_ingest_jobs_brain_id ON ingest_jobs (brain_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_ingest_jobs_source_id ON ingest_jobs (source_id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ingest_jobs")
