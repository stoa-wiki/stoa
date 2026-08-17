"""add retry/checkpoint/heartbeat columns to ingest_jobs

Revision ID: 0007
Revises: 0006
Create Date: 2026-06-23
"""
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: a fresh DB gets these from Base.metadata.create_all() (migration 0001).
    op.execute("ALTER TABLE ingest_jobs ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE ingest_jobs ADD COLUMN IF NOT EXISTS max_attempts INTEGER NOT NULL DEFAULT 3")
    op.execute("ALTER TABLE ingest_jobs ADD COLUMN IF NOT EXISTS next_retry_at TIMESTAMPTZ")
    op.execute("ALTER TABLE ingest_jobs ADD COLUMN IF NOT EXISTS job_input JSONB")
    op.execute("ALTER TABLE ingest_jobs ADD COLUMN IF NOT EXISTS checkpoint JSONB")
    op.execute("ALTER TABLE ingest_jobs ADD COLUMN IF NOT EXISTS heartbeat_at TIMESTAMPTZ")
    op.execute("CREATE INDEX IF NOT EXISTS ix_ingest_jobs_status ON ingest_jobs (status)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ingest_jobs_next_retry ON ingest_jobs (next_retry_at) "
        "WHERE status = 'retrying'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_ingest_jobs_next_retry")
    op.execute("DROP INDEX IF EXISTS ix_ingest_jobs_status")
    for col in ("attempts", "max_attempts", "next_retry_at", "job_input", "checkpoint", "heartbeat_at"):
        op.execute(f"ALTER TABLE ingest_jobs DROP COLUMN IF EXISTS {col}")
