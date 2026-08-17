"""Inert, nullable, denormalized tenant_id on every tenant-scoped table.

Each of the 12 brain_id-scoped child tables gets a nullable, indexed `tenant_id` UUID column. It is:
  - NULLABLE  — NULL in single-user/none-mode, so behavior is byte-identical (the OSS engine never
                populates or reads it);
  - DENORMALIZED — a column on EVERY scoped table, so a future row-level-security layer can
                match ONE indexed column with no join;
  - INERT     — scaffolding only. No OSS code reads or writes it; the actual RLS walls, accounts
                tables, and org-roles are DEFERRED to an optional deployment layer.

These tests pin the shape (models declare it, the migration adds it idempotently, inserts default
NULL) without asserting any behavior — because there is no behavior yet, by design."""
import pytest
from sqlalchemy import text

from stoa.models import (
    Base, Brain, BrainGrant, Chunk, Claim, Edge, Event, Favorite, IngestJob, MaintenanceJob, Node,
    Page, PageLink, Source,
)

# The 12 tenant-scoped child tables (all brain_id-scoped). Brain itself carries owner_id, not
# tenant_id — a brain's tenant is derived from its owner; the child rows carry it
# denormalized so RLS never has to join back to brains. brain_grants (a share-ACL) and favorites
# (a user's starred items) are tenant-scoped too — they carry the seam so the FK-closure of brains
# is complete and no later migration is needed to add a missed table.
SCOPED_MODELS = [
    Source, Chunk, Node, Edge, Claim, Page, PageLink, MaintenanceJob, IngestJob, Event,
    BrainGrant, Favorite,
]

# (table name -> index name) the migration is expected to create.
SCOPED_TABLES = {
    "sources", "chunks", "nodes", "edges", "claims",
    "pages", "page_links", "maintenance_jobs", "ingest_jobs", "events",
    "brain_grants", "favorites",
}

# The idempotent SQL the migration runs — asserted runnable TWICE without error (IF NOT EXISTS).
def _tenant_ddl(tables):
    stmts = []
    for t in tables:
        stmts.append(f'ALTER TABLE {t} ADD COLUMN IF NOT EXISTS tenant_id UUID')
        stmts.append(f'CREATE INDEX IF NOT EXISTS ix_{t}_tenant_id ON {t} (tenant_id)')
    return stmts


@pytest.mark.parametrize("model", SCOPED_MODELS, ids=[m.__name__ for m in SCOPED_MODELS])
def test_model_declares_nullable_tenant_id(model):
    col = model.__table__.c.get("tenant_id")
    assert col is not None, f"{model.__name__} is missing the tenant_id column"
    assert col.nullable is True, f"{model.__name__}.tenant_id must be nullable (NULL in single-user)"


@pytest.mark.parametrize("model", SCOPED_MODELS, ids=[m.__name__ for m in SCOPED_MODELS])
def test_tenant_id_is_indexed(model):
    # Denormalized-for-RLS means the column must be indexed so a per-tenant filter is cheap.
    col = model.__table__.c.get("tenant_id")
    assert col.index is True, f"{model.__name__}.tenant_id should be indexed"


def test_the_twelve_expected_tables_have_it():
    got = {m.__tablename__ for m in SCOPED_MODELS}
    assert got == SCOPED_TABLES
    assert len(SCOPED_TABLES) == 12, "the FK-closure of brains is 12 tenant-scoped tables"
    assert len(SCOPED_MODELS) == 12


def test_brain_carries_the_inert_tenant_id_but_is_never_an_rls_target():
    # brains AND identities now ALSO carry the inert tenant_id column — a future layer can
    # stamp it for attribution + to list a tenant's brains. Distinct from the 0024 CONTENT tables:
    # brains/identities are read BEFORE the tenant is known (auth/brain lookup is pre-tenant), so a
    # future RLS POLICY on them is FORBIDDEN (a policy that filters pre-tenant would brick auth). The
    # column here is inert scaffolding only; the "no policy" invariant is guarded separately. So brains
    # is NOT in SCOPED_TABLES (the 0024 RLS-target set) yet still
    # carries the nullable, indexed seam.
    col = Brain.__table__.c.get("tenant_id")
    assert col is not None, "brains carries the inert tenant_id seam"
    assert col.nullable is True, "brains.tenant_id must be nullable (NULL in OSS → byte-identical)"
    assert col.index is True, "brains.tenant_id must be indexed"
    assert "brains" not in SCOPED_TABLES, "brains is pre-tenant — never a 0024 RLS target"


def test_migration_adds_tenant_id_and_defaults_null(pg_url):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect

    engine = create_engine(pg_url, future=True)
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")

    insp = inspect(engine)
    for t in SCOPED_TABLES:
        cols = {c["name"] for c in insp.get_columns(t)}
        assert "tenant_id" in cols, f"{t} missing tenant_id after upgrade"
        idx = {ix["name"] for ix in insp.get_indexes(t)}
        assert f"ix_{t}_tenant_id" in idx, f"{t} missing ix_{t}_tenant_id after upgrade"

    # An inserted row defaults tenant_id to NULL (inert; nothing populates it in OSS). Insert via the
    # ORM so the model's Python-side column defaults fill (a raw INSERT would trip NOT-NULL on the
    # other columns); we only care that tenant_id comes back NULL when no one sets it.
    from sqlalchemy.orm import Session as _Session
    with _Session(engine) as sess:
        brain = Brain(name="B")
        sess.add(brain)
        sess.flush()
        src = Source(brain_id=brain.id, title="s", storage_uri="file://x")
        sess.add(src)
        sess.commit()
        got = sess.execute(
            text("SELECT tenant_id FROM sources WHERE id = :id"), {"id": src.id}).scalar()
    assert got is None, "tenant_id must default to NULL on insert (inert in single-user)"
    engine.dispose()


def test_migration_is_idempotent(pg_url):
    # The IF NOT EXISTS guards mean the upgrade SQL can run twice (fresh-DB create_all + migration,
    # or a re-run) without error. Prove it: after upgrade-to-head, re-run the raw DDL a second time.
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    engine = create_engine(pg_url, future=True)
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")

    # Second application of the exact idempotent statements must NOT raise.
    with engine.begin() as conn:
        for stmt in _tenant_ddl(SCOPED_TABLES):
            conn.execute(text(stmt))
    engine.dispose()


def test_migration_downgrade_drops_tenant_id(pg_url):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect

    engine = create_engine(pg_url, future=True)
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0023")  # roll back JUST the tenant_id columns/indexes

    insp = inspect(engine)
    for t in SCOPED_TABLES:
        cols = {c["name"] for c in insp.get_columns(t)}
        assert "tenant_id" not in cols, f"{t} still has tenant_id after downgrade"
        assert t in set(insp.get_table_names()), f"{t} table itself must survive downgrade"
    engine.dispose()


def _brain_scoped_mappers():
    """Every mapped ORM class whose table has a `brain_id` FK column — the FK-closure of `brains`.

    Dynamic (walks Base's registry) so a NEW brain-scoped model added later is caught automatically,
    rather than depending on the hand-maintained SCOPED_MODELS list above."""
    out = []
    for mapper in Base.registry.mappers:
        cls = mapper.class_
        table = cls.__table__
        col = table.c.get("brain_id")
        if col is None:
            continue
        if any(fk.column.table.name == "brains" for fk in col.foreign_keys):
            out.append(cls)
    return out


def _load_migration_0024():
    """Load migration 0024 by file path — its module name starts with a digit and lives in a
    non-package dir, so a plain import won't work. We only need its `_TABLES` tuple."""
    import importlib.util
    import pathlib
    path = (pathlib.Path(__file__).resolve().parents[1]
            / "migrations" / "versions" / "0024_tenant_id_columns.py")
    spec = importlib.util.spec_from_file_location("_stoa_migration_0024", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# Brain-scoped tables BORN WITH the seam in their own create-table migration (added after 0024, so
# NOT in 0024's ALTER-TABLE retrofit set — 0024 couldn't touch a table that didn't exist yet). Their
# create-table migration declares tenant_id/owner_id inline; the migration-coverage check below
# accepts either home. Keep this list in sync when a new greenfield brain-scoped table lands.
GREENFIELD_SEAM_TABLES = {
    "conversations",   # Layer-1 threads — migration 0027
    "messages",        # Layer-1 threads — migration 0027
    # Self-building vocabulary — migration 0034 (born with tenant_id inline).
    "entity_type",
    "relation_type",
    "type_merge_suggestion",
    "type_merge",
    # C3 group-based brain sharing — migration 0039 (born with a standalone-indexed tenant_id seam).
    "brain_group_grants",
}


def test_drift_guard_every_brain_scoped_model_carries_the_tenant_seam():
    """DRIFT GUARD: any mapped class with a brain_id FK MUST carry the inert tenant_id seam AND have
    that seam reach a real (upgraded) DB via a migration — either 0024's retrofit _TABLES (the
    pre-0024 tables) OR its own create-table migration for a greenfield table (GREENFIELD_SEAM_TABLES,
    e.g. 0027's conversations/messages). This stops a future brain-scoped model from silently skipping
    the "every scoped table, no join" invariant (which would force a one-way public-repo migration)."""
    _m = _load_migration_0024()

    scoped = _brain_scoped_mappers()
    # Guard the guard: it must actually find the known closure (not silently discover zero). The 12
    # 0024-retrofit content tables + the greenfield seam tables born with it in their own migration.
    expected = len(SCOPED_MODELS) + len(GREENFIELD_SEAM_TABLES)
    assert len(scoped) == expected, (
        f"expected {expected} brain_id-scoped models, found {len(scoped)}: "
        f"{sorted(c.__name__ for c in scoped)}"
    )
    migration_tables = set(_m._TABLES) | GREENFIELD_SEAM_TABLES
    for cls in scoped:
        col = cls.__table__.c.get("tenant_id")
        assert col is not None, (
            f"{cls.__name__} has a brain_id FK but no tenant_id — the tenancy seam is incomplete"
        )
        assert col.nullable is True, f"{cls.__name__}.tenant_id must be nullable"
        assert col.index is True, f"{cls.__name__}.tenant_id must be indexed"
        assert cls.__tablename__ in migration_tables, (
            f"{cls.__tablename__} is brain-scoped but its tenant_id seam is in NO migration "
            f"(neither 0024 _TABLES nor GREENFIELD_SEAM_TABLES)"
        )
