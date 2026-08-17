"""instance_settings table + brains.task_model_overrides

Revision ID: 0010
Revises: 0009
Create Date: 2026-06-26
"""
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: a fresh DB gets these from Base.metadata.create_all() (migration 0001).
    op.execute(
        "CREATE TABLE IF NOT EXISTS instance_settings ("
        " id INTEGER PRIMARY KEY,"
        " llm_provider VARCHAR(20) NOT NULL DEFAULT '',"
        " openai_api_key TEXT NOT NULL DEFAULT '',"
        " anthropic_api_key TEXT NOT NULL DEFAULT '',"
        " bedrock_api_key TEXT NOT NULL DEFAULT '',"
        " ollama_base_url TEXT NOT NULL DEFAULT '',"
        " aws_region VARCHAR(50) NOT NULL DEFAULT '',"
        " model_describe TEXT NOT NULL DEFAULT '',"
        " model_extract TEXT NOT NULL DEFAULT '',"
        " model_reconcile TEXT NOT NULL DEFAULT '',"
        " model_chat TEXT NOT NULL DEFAULT '',"
        " model_embed TEXT NOT NULL DEFAULT '',"
        " updated_at TIMESTAMPTZ NOT NULL DEFAULT now()"
        ")"
    )
    op.execute("ALTER TABLE brains ADD COLUMN IF NOT EXISTS task_model_overrides JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE brains DROP COLUMN IF EXISTS task_model_overrides")
    op.execute("DROP TABLE IF EXISTS instance_settings")
