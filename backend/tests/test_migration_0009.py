"""Migration 0009 schema-guard. DB-backed — skips cleanly without Postgres (testcontainers /
STOA_TEST_DATABASE_URL). The conftest db_session builds via Base.metadata.create_all (not Alembic),
so this verifies the post-Task-4 schema the migration must produce: per-brain embedder columns and
dimensionless vector columns. The migration's ALTER+backfill on a populated pre-0009 DB is proven
separately in the real-loop check."""
from sqlalchemy import text


def test_brains_have_embedder_columns(db_session):
    cols = db_session.execute(text(
        "SELECT column_name FROM information_schema.columns WHERE table_name='brains'"
    )).scalars().all()
    assert "embed_model_id" in cols
    assert "embed_dim" in cols


def test_vector_columns_are_dimensionless(db_session):
    # pgvector dimensionless columns report atttypmod = -1.
    for table in ("chunks", "nodes", "pages"):
        typmod = db_session.execute(text(
            "SELECT a.atttypmod FROM pg_attribute a "
            "JOIN pg_class c ON c.oid = a.attrelid "
            f"WHERE c.relname = '{table}' AND a.attname = 'embedding'"
        )).scalar()
        assert typmod == -1, f"{table}.embedding should be dimensionless (got typmod {typmod})"
