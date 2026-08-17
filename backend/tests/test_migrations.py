from sqlalchemy import select

from stoa.models import Brain, Node, Edge, Claim


def test_brain_node_edge_claim_roundtrip(db_session):
    brain = Brain(name="Test Brain", description="d")
    db_session.add(brain)
    db_session.flush()

    a = Node(brain_id=brain.id, name="Alice", type="person")
    b = Node(brain_id=brain.id, name="Acme", type="org")
    db_session.add_all([a, b])
    db_session.flush()

    db_session.add(Edge(brain_id=brain.id, src_node_id=a.id, dst_node_id=b.id, relation="works_at"))
    db_session.add(Claim(brain_id=brain.id, node_id=a.id, text="Alice joined in 2020"))
    db_session.commit()

    edges = db_session.execute(select(Edge).where(Edge.brain_id == brain.id)).scalars().all()
    claims = db_session.execute(select(Claim).where(Claim.node_id == a.id)).scalars().all()
    assert len(edges) == 1 and edges[0].relation == "works_at"
    assert len(claims) == 1 and "2020" in claims[0].text


def test_vector_column_accepts_embedding(db_session):
    from stoa.models import Chunk, Source

    brain = Brain(name="B")
    db_session.add(brain)
    db_session.flush()
    src = Source(brain_id=brain.id, title="s", storage_uri="file://x")
    db_session.add(src)
    db_session.flush()

    db_session.add(Chunk(brain_id=brain.id, source_id=src.id, text="t", ordinal=0,
                         embedding=[0.1] * 1024))
    db_session.commit()
    got = db_session.query(Chunk).one()
    assert len(got.embedding) == 1024


def test_alembic_migration_creates_same_tables(pg_url):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text

    engine = create_engine(pg_url, future=True)
    from stoa.models import Base
    Base.metadata.drop_all(engine)
    # Also clear alembic's own bookkeeping so the upgrade actually re-runs from scratch
    # against a persistent DB (without this, alembic sees "already at head" and no-ops).
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")

    insp = inspect(engine)
    tables = set(insp.get_table_names())
    assert {"brains", "sources", "chunks", "nodes", "edges", "claims",
            "pages", "page_links", "maintenance_jobs", "events", "ingest_jobs"} <= tables
    # 0004 history columns present after upgrade to head
    claim_cols = {c["name"] for c in insp.get_columns("claims")}
    edge_cols = {c["name"] for c in insp.get_columns("edges")}
    assert {"created_at", "superseded_at"} <= claim_cols
    assert "created_at" in edge_cols
    # 0006 GIN index on nodes.aliases for fast learned-alias lookup
    node_indexes = {ix["name"] for ix in insp.get_indexes("nodes")}
    assert "ix_nodes_aliases" in node_indexes
    # 0007 resilience columns + indexes on ingest_jobs; must match the model exactly
    from stoa.models import Base as _Base
    job_cols = {c["name"] for c in insp.get_columns("ingest_jobs")}
    assert {"attempts", "max_attempts", "next_retry_at",
            "job_input", "checkpoint", "heartbeat_at"} <= job_cols
    assert job_cols == {c.name for c in _Base.metadata.tables["ingest_jobs"].columns}
    job_indexes = {ix["name"] for ix in insp.get_indexes("ingest_jobs")}
    assert {"ix_ingest_jobs_status", "ix_ingest_jobs_next_retry"} <= job_indexes
    # 0011 full-text search: generated tsvector column + GIN index on chunks
    chunk_cols = {c["name"] for c in insp.get_columns("chunks")}
    assert "textsearch" in chunk_cols
    chunk_indexes = {ix["name"] for ix in insp.get_indexes("chunks")}
    assert "chunks_textsearch_idx" in chunk_indexes
    # 0013 contextual retrieval: embed_text + context columns on chunks
    assert {"embed_text", "context"} <= chunk_cols
    # 0033 B₁ tamper-evident seal: hash-chain columns + the UNIQUE (brain_id, seq) index on events;
    # the migrated events table must match the model exactly (create_all ↔ migration convergence).
    event_cols = {c["name"] for c in insp.get_columns("events")}
    assert {"seq", "prev_hash", "entry_hash"} <= event_cols
    assert event_cols == {c.name for c in _Base.metadata.tables["events"].columns}
    event_indexes = {ix["name"] for ix in insp.get_indexes("events")}
    assert "uq_events_brain_seq" in event_indexes
    # 0036 Feature A: claim source-span + faithfulness columns + the indexed chunk_id FK; the migrated
    # claims table must match the model exactly (create_all ↔ migration convergence).
    assert {"chunk_id", "source_quote", "quote_start", "quote_end", "source_verified"} <= claim_cols
    assert claim_cols == {c.name for c in _Base.metadata.tables["claims"].columns}
    assert "ix_claims_chunk_id" in {ix["name"] for ix in insp.get_indexes("claims")}
    engine.dispose()


def test_migration_0034_vocab_tables_and_columns(pg_url):
    """The four self-building-vocabulary tables + the node/edge canonical FKs appear
    after upgrade to head, and each migrated table matches the ORM model EXACTLY (the create_all ↔
    migration convergence guarantee — the db_session fixture builds via create_all, alembic via 0034)."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text

    engine = create_engine(pg_url, future=True)
    from stoa.models import Base
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")

    insp = inspect(engine)
    tables = set(insp.get_table_names())
    assert {"entity_type", "relation_type", "type_merge_suggestion", "type_merge"} <= tables

    # Each vocab table's migrated columns must equal the model's columns exactly.
    for t in ("entity_type", "relation_type", "type_merge_suggestion", "type_merge"):
        migrated = {c["name"] for c in insp.get_columns(t)}
        model_cols = {c.name for c in Base.metadata.tables[t].columns}
        assert migrated == model_cols, f"{t} migration/model column drift: {migrated ^ model_cols}"

    # relation_type carries the endpoint-type arrays; entity_type carries the schema.org/wikidata hints.
    assert {"domain_type_ids", "range_type_ids"} <= {c["name"] for c in insp.get_columns("relation_type")}
    assert {"schema_org_type", "wikidata_qid"} <= {c["name"] for c in insp.get_columns("entity_type")}

    # The additive node/edge canonical FKs + their indexes.
    assert "canonical_type_id" in {c["name"] for c in insp.get_columns("nodes")}
    assert "canonical_relation_id" in {c["name"] for c in insp.get_columns("edges")}
    assert "ix_nodes_canonical_type_id" in {ix["name"] for ix in insp.get_indexes("nodes")}
    assert "ix_edges_canonical_relation_id" in {ix["name"] for ix in insp.get_indexes("edges")}
    engine.dispose()


def test_migration_0034_vocab_downgrades_and_reupgrades(pg_url):
    """A clean rollback to 0033 drops the four vocab tables + the node/edge canonical FK columns (leaving
    the base tables untouched), and re-running 0034.upgrade() on that now-vocab-less DB recreates them
    matching the model column-for-column. The re-upgrade exercises 0034's FORWARD DDL on the genuine
    old-deployment path (0001's create_all can't cover it, since it always builds the live metadata)."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text

    engine = create_engine(pg_url, future=True)
    from stoa.models import Base
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0033")

    insp = inspect(engine)
    tables = set(insp.get_table_names())
    assert not ({"entity_type", "relation_type", "type_merge_suggestion", "type_merge"} & tables)
    assert "canonical_type_id" not in {c["name"] for c in insp.get_columns("nodes")}
    assert "canonical_relation_id" not in {c["name"] for c in insp.get_columns("edges")}
    assert {"nodes", "edges"} <= tables  # base tables themselves untouched

    # Re-run 0034's forward DDL on the vocab-less DB (the real migrate-an-existing-brain path).
    command.upgrade(cfg, "0034")
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    assert {"entity_type", "relation_type", "type_merge_suggestion", "type_merge"} <= tables
    for t in ("entity_type", "relation_type", "type_merge_suggestion", "type_merge"):
        migrated = {c["name"] for c in insp.get_columns(t)}
        model_cols = {c.name for c in Base.metadata.tables[t].columns}
        assert migrated == model_cols, f"{t} forward-DDL/model column drift: {migrated ^ model_cols}"
    assert "canonical_type_id" in {c["name"] for c in insp.get_columns("nodes")}
    assert "canonical_relation_id" in {c["name"] for c in insp.get_columns("edges")}
    engine.dispose()


def test_migration_0035_type_merge_applied_unique_index(pg_url):
    """A red-team backstop: the partial UNIQUE index on `type_merge (loser_id) WHERE
    status='applied'` appears after upgrade to head AND is genuinely (re)created by 0035's FORWARD DDL on
    the old-deployment path — downgrade to 0034 drops it, re-upgrade to 0035 recreates it. Also proves the
    create_all ↔ migration convergence: the ORM declares the same-named partial index via postgresql_where,
    so it exists on both paths."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text

    engine = create_engine(pg_url, future=True)
    from stoa.models import Base
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")

    insp = inspect(engine)
    assert "uq_type_merge_applied_loser" in {ix["name"] for ix in insp.get_indexes("type_merge")}

    # Roll back JUST 0035 → the partial index is dropped, the table itself untouched.
    command.downgrade(cfg, "0034")
    insp = inspect(engine)
    assert "uq_type_merge_applied_loser" not in {ix["name"] for ix in insp.get_indexes("type_merge")}
    assert "type_merge" in set(insp.get_table_names())

    # Re-run 0035's forward DDL on the index-less DB (the real migrate-an-existing-deployment path,
    # which 0001's create_all cannot cover since it always builds the live metadata).
    command.upgrade(cfg, "0035")
    insp = inspect(engine)
    assert "uq_type_merge_applied_loser" in {ix["name"] for ix in insp.get_indexes("type_merge")}
    engine.dispose()


def test_migration_runs_with_percent_in_password(pg_url, monkeypatch):
    """Regression: an RDS-style password with a percent-encoded char (e.g. `%2C`) must not
    break `alembic upgrade`. env.py routes the URL straight to create_engine, NOT through
    alembic's configparser (which treats `%` as interpolation syntax and would raise
    'invalid interpolation syntax'). This is the exact failure that crashed the first cloud
    deploy. We exercise the env.py resolution path by setting STOA_DATABASE_URL (the
    entrypoint path) — with a real %-bearing role so the connect actually succeeds."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text
    from urllib.parse import quote, urlsplit, urlunsplit

    admin = create_engine(pg_url, future=True)
    from stoa.models import Base
    Base.metadata.drop_all(admin)
    raw_pw = "p%2Cw,x"  # contains a literal '%' (the interpolation trigger) and a comma
    with admin.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
        conn.execute(text('DROP ROLE IF EXISTS pct_user'))
        conn.execute(text(f"CREATE ROLE pct_user LOGIN PASSWORD '{raw_pw}' SUPERUSER"))

    # Build a DSN for that role with the password percent-encoded (what the entrypoint does).
    parts = urlsplit(pg_url)
    hostport = parts.netloc.split("@")[-1]  # strip any existing creds
    pct_url = urlunsplit((parts.scheme, f"pct_user:{quote(raw_pw, safe='')}@{hostport}",
                          parts.path, parts.query, parts.fragment))
    assert "%" in pct_url  # the URL genuinely carries a percent sign

    # env.py reads Settings().database_url from STOA_DATABASE_URL; this is the entrypoint path.
    monkeypatch.setenv("STOA_DATABASE_URL", pct_url)
    cfg = Config("alembic.ini")  # leave sqlalchemy.url at the default so env.py uses Settings()
    command.upgrade(cfg, "head")  # must NOT raise the configparser interpolation error

    insp = __import__("sqlalchemy").inspect(admin)
    assert "brains" in set(insp.get_table_names())
    with admin.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
        Base.metadata.drop_all(admin)
        conn.execute(text("DROP ROLE IF EXISTS pct_user"))
    admin.dispose()


def test_migration_0007_ingest_job_retry_downgrades(pg_url):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text

    engine = create_engine(pg_url, future=True)
    from stoa.models import Base
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0006")  # roll back just the retry/checkpoint/heartbeat columns

    insp = inspect(engine)
    job_cols = {c["name"] for c in insp.get_columns("ingest_jobs")}
    assert not ({"attempts", "max_attempts", "next_retry_at",
                 "job_input", "checkpoint", "heartbeat_at"} & job_cols)
    job_indexes = {ix["name"] for ix in insp.get_indexes("ingest_jobs")}
    assert not ({"ix_ingest_jobs_status", "ix_ingest_jobs_next_retry"} & job_indexes)
    assert "ingest_jobs" in set(insp.get_table_names())  # table itself untouched
    engine.dispose()


def test_migration_0006_aliases_index_downgrades(pg_url):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text

    engine = create_engine(pg_url, future=True)
    from stoa.models import Base
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0005")  # roll back just the aliases index

    insp = inspect(engine)
    assert "ix_nodes_aliases" not in {ix["name"] for ix in insp.get_indexes("nodes")}
    assert "nodes" in set(insp.get_table_names())  # table itself untouched
    engine.dispose()


def test_migration_0008_source_description_downgrades(pg_url):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text

    engine = create_engine(pg_url, future=True)
    from stoa.models import Base
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")

    # Verify the column is present after upgrade
    cols_after_upgrade = {c["name"] for c in inspect(engine).get_columns("sources")}
    assert "description" in cols_after_upgrade

    command.downgrade(cfg, "0007")  # roll back just the description column

    insp = inspect(engine)
    cols_after_downgrade = {c["name"] for c in insp.get_columns("sources")}
    assert "description" not in cols_after_downgrade
    assert "sources" in set(insp.get_table_names())  # table itself untouched
    engine.dispose()


def test_migration_0021_favorites_up_and_down(pg_url):
    # The favorites table + its two partial unique indexes appear after upgrade to head, and
    # a clean rollback to 0020 drops them (idempotent ADD/DROP pattern).
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text

    engine = create_engine(pg_url, future=True)
    from stoa.models import Base
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")

    insp = inspect(engine)
    assert "favorites" in set(insp.get_table_names())
    fav_cols = {c["name"] for c in insp.get_columns("favorites")}
    # tenant_id is the inert tenancy seam (nullable, denormalized; added on every
    # brain_id-scoped table by migration 0024) — see test_tenant_id_columns.py.
    assert {"id", "owner_id", "brain_id", "item_type", "item_ref", "created_at", "tenant_id"} == fav_cols
    fav_idx = {ix["name"] for ix in insp.get_indexes("favorites")}
    assert {"uq_favorite_owner_item", "uq_favorite_none_item"} <= fav_idx

    command.downgrade(cfg, "0020")
    insp = inspect(engine)
    assert "favorites" not in set(insp.get_table_names())
    engine.dispose()


def test_favorites_create_all_and_migration_converge(pg_url):
    # The migration 0021 path (above) and the Base.metadata.create_all path (db_session fixture)
    # must produce the SAME favorites table shape — the ORM declares the two partial indexes via
    # postgresql_where so create_all emits them too. Assert create_all yields both indexes.
    from sqlalchemy import create_engine, inspect, text
    engine = create_engine(pg_url, future=True)
    from stoa.models import Base
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    insp = inspect(engine)
    assert "favorites" in set(insp.get_table_names())
    fav_idx = {ix["name"] for ix in insp.get_indexes("favorites")}
    assert {"uq_favorite_owner_item", "uq_favorite_none_item"} <= fav_idx
    engine.dispose()


def test_migration_0028_curation_shared_up_and_down(pg_url):
    # curation_shared appears on brains after upgrade to head (default false), and rolling back to
    # 0027 drops it. Idempotent ADD/DROP pattern, mirroring 0016 (auto_write).
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text

    engine = create_engine(pg_url, future=True)
    from stoa.models import Base
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")

    insp = inspect(engine)
    assert "curation_shared" in {c["name"] for c in insp.get_columns("brains")}

    command.downgrade(cfg, "0027")
    insp = inspect(engine)
    brain_cols = {c["name"] for c in insp.get_columns("brains")}
    assert "curation_shared" not in brain_cols
    assert "auto_write" in brain_cols  # 0016's column untouched by the 0028 rollback
    assert "brains" in set(insp.get_table_names())
    engine.dispose()


def test_migration_0011_textsearch_downgrades(pg_url):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text

    engine = create_engine(pg_url, future=True)
    from stoa.models import Base
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")
    # column + index present after upgrade
    insp = inspect(engine)
    assert "textsearch" in {c["name"] for c in insp.get_columns("chunks")}
    assert "chunks_textsearch_idx" in {ix["name"] for ix in insp.get_indexes("chunks")}

    command.downgrade(cfg, "0010")  # roll back just the FTS column + index

    insp = inspect(engine)
    assert "textsearch" not in {c["name"] for c in insp.get_columns("chunks")}
    assert "chunks_textsearch_idx" not in {ix["name"] for ix in insp.get_indexes("chunks")}
    assert "chunks" in set(insp.get_table_names())  # table itself untouched
    engine.dispose()
