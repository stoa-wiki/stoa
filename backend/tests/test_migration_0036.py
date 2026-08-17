"""Migration 0036 adds the claim source-span + faithfulness columns, matching the
ORM model column-for-column (the create_all ↔ migration convergence guarantee), with a working down/up."""


def _upgrade_head(pg_url):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text
    from stoa.models import Base

    engine = create_engine(pg_url, future=True)
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")
    return engine, cfg


def test_migration_0036_adds_claim_span_columns_and_index(pg_url):
    from sqlalchemy import inspect
    from stoa.models import Base

    engine, _ = _upgrade_head(pg_url)
    insp = inspect(engine)
    claim_cols = {c["name"] for c in insp.get_columns("claims")}
    assert {"chunk_id", "source_quote", "quote_start", "quote_end", "source_verified"} <= claim_cols
    # create_all ↔ migration convergence: the migrated claims table matches the model exactly.
    assert claim_cols == {c.name for c in Base.metadata.tables["claims"].columns}
    # the indexed chunk_id FK
    assert "ix_claims_chunk_id" in {ix["name"] for ix in insp.get_indexes("claims")}
    engine.dispose()


def test_migration_0036_downgrades_and_reupgrades(pg_url):
    from alembic import command
    from sqlalchemy import inspect
    from stoa.models import Base

    engine, cfg = _upgrade_head(pg_url)
    command.downgrade(cfg, "0035")  # roll back just the span columns + index
    insp = inspect(engine)
    claim_cols = {c["name"] for c in insp.get_columns("claims")}
    assert not ({"chunk_id", "source_quote", "quote_start", "quote_end", "source_verified"} & claim_cols)
    assert "ix_claims_chunk_id" not in {ix["name"] for ix in insp.get_indexes("claims")}
    assert "claims" in set(insp.get_table_names())  # base table itself untouched

    # Re-run 0036's forward DDL on the column-less DB (the real migrate-an-existing-deployment path,
    # which 0001's create_all cannot cover since it always builds the live metadata).
    command.upgrade(cfg, "0036")
    insp = inspect(engine)
    claim_cols = {c["name"] for c in insp.get_columns("claims")}
    assert {"chunk_id", "source_quote", "quote_start", "quote_end", "source_verified"} <= claim_cols
    # Verify 0036 IN ISOLATION: at exactly revision 0036 the later Feature-C valid-time columns (added by
    # 0037) are NOT yet present — so we can't assert full-model equality here (the model is ahead by 0037).
    assert not ({"valid_from", "valid_to", "valid_precision"} & claim_cols)
    assert "ix_claims_chunk_id" in {ix["name"] for ix in insp.get_indexes("claims")}
    engine.dispose()
