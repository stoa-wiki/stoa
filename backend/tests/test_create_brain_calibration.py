"""Brain creation populates Brain.calibrated_thresholds best-effort (API + CLI), gated on a real
provider. The `fake` test provider leaves it NULL (byte-identical fallback); a real, table-known
embedder (Titan) gets the pinned per-embedder knobs with NO network (table-first)."""
import uuid

from sqlalchemy import select

from stoa.models import Brain


def _brain_row(client_db, bid):
    factory = client_db._stoa_session_factory
    with factory() as s:
        return s.get(Brain, uuid.UUID(bid))


# ── API create ───────────────────────────────────────────────────────────────────────────────────────
def test_api_create_fake_provider_leaves_calibration_null(client_db):
    """Zero regression: a fake-provider brain has NO calibration record → global Settings fallback."""
    from stoa.api import deps
    from stoa.config import Settings
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_settings_dep] = lambda: Settings(_env_file=None, llm_provider="fake")

    bid = client_db.post("/brains", json={"name": "FakeCal"}).json()["id"]
    assert _brain_row(client_db, bid).calibrated_thresholds is None


def test_api_create_real_provider_stamps_table_calibration(client_db):
    """A Bedrock/Titan brain gets the pinned Titan knobs at creation (table-first → no embedder call)."""
    from stoa.api import deps
    from stoa.config import Settings
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_settings_dep] = lambda: Settings(
        _env_file=None, llm_provider="bedrock", aws_region="us-west-2")

    r = client_db.post("/brains", json={"name": "TitanCal"})
    assert r.status_code == 201
    bid = r.json()["id"]
    row = _brain_row(client_db, bid)
    assert row.embed_model_id == "bedrock/amazon.titan-embed-text-v2:0"
    assert row.calibrated_thresholds == {
        "suggest_sim": 0.18, "high_sim": 0.92, "contradiction_max_distance": 0.80,
        "seed_max_distance": 0.25, "separable": False}


def test_api_create_never_blocks_on_calibration(client_db):
    """Even if calibration can't be derived, create must succeed (201) — best-effort, never fatal."""
    from stoa.api import deps
    from stoa.config import Settings
    app = client_db._stoa_app
    # An unknown embedder id via STOA_MODEL_EMBED forces the probe path; with no reachable embedder it
    # fails → calibrated_thresholds stays NULL, but the brain is still created.
    app.dependency_overrides[deps.get_settings_dep] = lambda: Settings(
        _env_file=None, llm_provider="bedrock", aws_region="us-west-2",
        model_embed="bedrock/some-unknown-embedder-xyz")
    r = client_db.post("/brains", json={"name": "UnknownEmbed"})
    assert r.status_code == 201
    # calibration may be NULL (probe unreachable) — the point is creation didn't crash.
    _brain_row(client_db, r.json()["id"])  # row exists


# ── CLI create-brain ───────────────────────────────────────────────────────────────────────────────
def test_cli_create_fake_provider_leaves_calibration_null(pg_url, monkeypatch):
    from sqlalchemy import create_engine, text
    from stoa.models import Base
    from stoa import cli

    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("STOA_DATABASE_URL", pg_url)
    monkeypatch.setenv("STOA_LLM_PROVIDER", "fake")

    rc = cli.main(["create-brain", "CliFake"])
    assert rc == 0
    with engine.begin() as conn:
        rows = list(conn.execute(select(Brain.name, Brain.calibrated_thresholds)))
    assert rows and rows[0].name == "CliFake" and rows[0].calibrated_thresholds is None
    engine.dispose()


def test_cli_create_real_provider_stamps_table_calibration(pg_url, monkeypatch):
    from sqlalchemy import create_engine, text
    from stoa.models import Base
    from stoa import cli

    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("STOA_DATABASE_URL", pg_url)
    monkeypatch.setenv("STOA_LLM_PROVIDER", "bedrock")
    monkeypatch.setenv("STOA_AWS_REGION", "us-west-2")

    rc = cli.main(["create-brain", "CliTitan"])
    assert rc == 0
    with engine.begin() as conn:
        rows = list(conn.execute(select(Brain.name, Brain.calibrated_thresholds)))
    assert rows and rows[0].calibrated_thresholds == {
        "suggest_sim": 0.18, "high_sim": 0.92, "contradiction_max_distance": 0.80,
        "seed_max_distance": 0.25, "separable": False}
    engine.dispose()
