"""Migration 0037 adds the claim valid-time columns (valid_from / valid_to /
valid_precision), matching the ORM model column-for-column (create_all ↔ migration convergence), with a
working down/up. Additive + NULL-safe (no range type, no GiST exclusion constraint)."""

_C_COLS = {"valid_from", "valid_to", "valid_precision"}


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


def test_migration_0037_adds_valid_time_columns(pg_url):
    from sqlalchemy import inspect
    from stoa.models import Base

    engine, _ = _upgrade_head(pg_url)
    insp = inspect(engine)
    claim_cols = {c["name"] for c in insp.get_columns("claims")}
    assert _C_COLS <= claim_cols
    # create_all ↔ migration convergence: the migrated claims table matches the model exactly.
    assert claim_cols == {c.name for c in Base.metadata.tables["claims"].columns}
    # valid_from / valid_to are timestamptz; valid_precision is text — all nullable (additive/NULL-safe).
    col_by_name = {c["name"]: c for c in insp.get_columns("claims")}
    for name in _C_COLS:
        assert col_by_name[name]["nullable"] is True
    engine.dispose()


def test_migration_0037_downgrades_and_reupgrades(pg_url):
    from alembic import command
    from sqlalchemy import inspect
    from stoa.models import Base

    engine, cfg = _upgrade_head(pg_url)
    command.downgrade(cfg, "0036")  # roll back just the valid-time columns
    insp = inspect(engine)
    claim_cols = {c["name"] for c in insp.get_columns("claims")}
    assert not (_C_COLS & claim_cols)
    assert "claims" in set(insp.get_table_names())  # base table untouched

    # Re-run 0037's forward DDL on the column-less DB (the migrate-an-existing-deployment path).
    command.upgrade(cfg, "0037")
    insp = inspect(engine)
    claim_cols = {c["name"] for c in insp.get_columns("claims")}
    assert _C_COLS <= claim_cols
    assert claim_cols == {c.name for c in Base.metadata.tables["claims"].columns}
    engine.dispose()
