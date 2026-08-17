"""Migration 0038 adds Brain.calibrated_thresholds (JSONB, nullable) — the per-embedder
auto-calibration store. ADDITIVE + NULL-safe (existing brains stay NULL → global Settings fallback →
byte-identical), single head after 0037, with a working up/down and create_all ↔ migration convergence."""

_COL = "calibrated_thresholds"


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


def test_migration_0038_adds_calibrated_thresholds_column(pg_url):
    from sqlalchemy import inspect
    from stoa.models import Base

    engine, _ = _upgrade_head(pg_url)
    insp = inspect(engine)
    brain_cols = {c["name"] for c in insp.get_columns("brains")}
    assert _COL in brain_cols
    # create_all ↔ migration convergence: the migrated brains table matches the model exactly.
    assert brain_cols == {c.name for c in Base.metadata.tables["brains"].columns}
    col = {c["name"]: c for c in insp.get_columns("brains")}[_COL]
    assert col["nullable"] is True
    engine.dispose()


def test_migration_0038_single_head_after_0037(pg_url):
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    # Linearity (no branch) — robust to later migrations; the canonical "latest head" pin lives in
    # test_conversations_messages.test_single_alembic_head_is_0039. Here we only assert 0038's own
    # chain position (down_revision 0037) plus that the graph stays single-headed.
    assert len(list(heads)) == 1, f"expected a single (linear) head, got {heads}"
    rev = script.get_revision("0038")
    assert rev.down_revision == "0037"


def test_migration_0038_downgrades_and_reupgrades(pg_url):
    from alembic import command
    from sqlalchemy import inspect
    from stoa.models import Base

    engine, cfg = _upgrade_head(pg_url)
    command.downgrade(cfg, "0037")  # roll back just the calibrated_thresholds column
    insp = inspect(engine)
    brain_cols = {c["name"] for c in insp.get_columns("brains")}
    assert _COL not in brain_cols
    assert "brains" in set(insp.get_table_names())  # base table untouched

    command.upgrade(cfg, "0038")  # migrate-an-existing-deployment path
    insp = inspect(engine)
    brain_cols = {c["name"] for c in insp.get_columns("brains")}
    assert _COL in brain_cols
    assert brain_cols == {c.name for c in Base.metadata.tables["brains"].columns}
    engine.dispose()


def test_calibrated_thresholds_roundtrips_jsonb(pg_url):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from stoa.models import Base, Brain

    engine, _ = _upgrade_head(pg_url)
    with Session(engine) as s:
        b = Brain(name="calib", calibrated_thresholds={
            "suggest_sim": 0.42, "high_sim": 0.71,
            "contradiction_max_distance": 1.10, "separable": True})
        s.add(b)
        s.commit()
        got = s.get(Brain, b.id)
        assert got.calibrated_thresholds["suggest_sim"] == 0.42
        assert got.calibrated_thresholds["separable"] is True
        # a brain created without it is NULL (existing-brain byte-identical fallback)
        b2 = Brain(name="plain")
        s.add(b2)
        s.commit()
        assert s.get(Brain, b2.id).calibrated_thresholds is None
    engine.dispose()
