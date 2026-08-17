"""Migration 0010 schema-guard. DB-backed — skips without Postgres. conftest uses create_all (not
Alembic), so this asserts the post-Task-1 target schema; the migration's real apply is in the
real-loop / Step-4 check."""
from sqlalchemy import text


def test_instance_settings_table_exists(db_session):
    cols = db_session.execute(text(
        "SELECT column_name FROM information_schema.columns WHERE table_name='instance_settings'"
    )).scalars().all()
    for c in ("id", "llm_provider", "openai_api_key", "model_chat", "model_embed"):
        assert c in cols


def test_brains_have_task_model_overrides(db_session):
    cols = db_session.execute(text(
        "SELECT column_name FROM information_schema.columns WHERE table_name='brains'"
    )).scalars().all()
    assert "task_model_overrides" in cols
