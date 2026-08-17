"""The shared on-session-open hook (the SET LOCAL <RLS_GUC> tenant-scope seam).

An optional deployment layer can import stoa's engine and compose a tenant
boundary on top. This proves the ONE seam that lets such a layer scope every DB session to a
tenant: a module-level hook that fires at the top of the session lifetime on ALL THREE session
paths (db.session_scope, deps.get_session, runner.resume_job's `with factory()`).

Default is None -> NO-OP -> single-user/self-host behavior is byte-identical (the engine is
unaffected). That layer sets the hook to run `SET LOCAL <RLS_GUC> = <tenant>` for Postgres
row-level security. The hook MUST tolerate an ownerless/None context without raising (the
recovery sweep + startup open sessions before any request identity exists). And a RAISING hook
(the bad-tenant case the seam exists for) must NOT leak the session/connection: the applier is
called INSIDE the try, so `finally: close()` always returns the connection to the pool while the
raise still propagates loudly.
"""
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

import stoa.db as db
from stoa.db import (
    RLS_GUC_NAME,
    apply_session_open_hook,  # noqa: F401 - imported to assert it's a public importable name
    session_scope,
    set_session_open_hook,
)


@pytest.fixture(autouse=True)
def _reset_hook():
    """AUTOUSE so NO test in this module can leak the module-level hook into the rest of the suite -
    a leaked hook that queried or raised would corrupt every subsequent DB test in the run. Reset
    to None both before and after each test (defence in depth against a leak in either direction)."""
    db._on_session_open = None
    try:
        yield
    finally:
        db._on_session_open = None


@pytest.fixture()
def factory(pg_url) -> sessionmaker:
    """A real session factory bound to the test Postgres (testcontainers/STOA_TEST_DATABASE_URL).
    No tables needed - the hook seam exercises SELECT 1 / set_config only. Exposes the engine on
    the factory so leak tests can read pool checkout counts."""
    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    f = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    f._stoa_engine = engine  # for pool-checkout assertions in the leak tests
    yield f
    engine.dispose()


def _raising_hook_that_touched_conn(session):
    """Mirror the REAL bad-tenant failure: the hook first checks out a connection (exactly as a
    `SET LOCAL <RLS_GUC> = <tenant>` / set_config hook does) and THEN fails. Touching the
    connection first is what makes a leak observable - a pure raise-before-query never acquires a
    connection, so there'd be nothing to leak. This is the scenario the seam exists for."""
    session.execute(text("SELECT 1"))  # checks out a pooled connection + opens a txn
    raise RuntimeError("bad tenant")


# --- the hook fires on all three session paths --------------------------------------------------

def test_hook_fires_on_session_scope(factory):
    seen: list = []
    set_session_open_hook(lambda s: seen.append(s))
    with session_scope(factory) as s:
        assert isinstance(s, Session)
    # Fired exactly once, with the very Session that was yielded.
    assert len(seen) == 1
    assert isinstance(seen[0], Session)
    assert seen[0] is s


def test_hook_fires_on_get_session(pg_url, monkeypatch):
    from stoa.api import deps

    engine = create_engine(pg_url, future=True)
    f = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    monkeypatch.setattr(deps, "_session_factory", f)

    seen: list = []
    set_session_open_hook(lambda s: seen.append(s))

    try:
        gen = deps.get_session()  # generator dependency - iterate it as FastAPI would
        s = next(gen)
        assert isinstance(s, Session)
        with pytest.raises(StopIteration):  # exhaust -> runs commit/close teardown
            next(gen)

        assert len(seen) == 1
        assert seen[0] is s
    finally:
        engine.dispose()


def test_hook_fires_on_resume_job(pg_url):
    """The THIRD call site: runner.resume_job opens a NATIVE `with session_factory() as s:` (NOT
    session_scope), so it's an independent path the other tests don't touch - deleting the hook
    call at runner.py leaves this the only red test (verified by mutation). We drive the REAL
    resume_job (not a hand-rolled equivalent): a random job_id finds no row, so the hook fires (it
    runs BEFORE the s.get) and the function early-returns without touching any provider - proving
    the seam on the actual code path."""
    from stoa.ingest.runner import resume_job
    from stoa.models import Base

    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)  # ingest_jobs must exist for s.get(IngestJob, ...)
    f = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)

    seen: list = []
    set_session_open_hook(lambda s: seen.append(s))

    try:
        # No matching job row -> s.get returns None -> early return; settings/storage/converter/llm
        # are never reached on this path, so None is safe for them.
        resume_job(session_factory=f, settings=None, storage=None, converter=None, llm=None,
                   job_id=uuid.uuid4())
        assert len(seen) == 1
        assert isinstance(seen[0], Session)
    finally:
        engine.dispose()


# --- default (no hook) is a byte-identical no-op ------------------------------------------------

def test_default_is_noop(factory, pg_url, monkeypatch):
    """No hook set -> default None -> both paths behave exactly as before (no error; a query works)."""
    from stoa.api import deps

    assert db._on_session_open is None

    # session_scope with no hook installed: a query still works.
    with session_scope(factory) as s:
        assert s.execute(text("SELECT 1")).scalar() == 1

    # get_session with no hook: iterate the dependency, run a query, teardown cleanly.
    monkeypatch.setattr(deps, "_session_factory", factory)
    gen = deps.get_session()
    s = next(gen)
    assert s.execute(text("SELECT 1")).scalar() == 1
    with pytest.raises(StopIteration):
        next(gen)


def test_hook_tolerates_none_context(factory):
    """A hook that early-returns on a None (ownerless) tenant context MUST NOT break the session
    flow - the recovery sweep + startup open sessions before any request identity exists, so a
    hook that blindly assumed a tenant would crash boot."""
    current_tenant = None  # simulate the ownerless context (startup / recovery sweep)
    fired: list = []

    def hook(session):
        fired.append("called")
        if current_tenant is None:
            return  # tolerate: nothing to scope, do nothing (must not raise)
        session.execute(
            text("SELECT set_config(:g, :v, true)"),
            {"g": RLS_GUC_NAME, "v": current_tenant},
        )

    set_session_open_hook(hook)
    with session_scope(factory) as s:
        assert s.execute(text("SELECT 1")).scalar() == 1  # flow unbroken
    assert fired == ["called"]


def test_hook_can_set_rls_guc_against_real_db(factory):
    """Proves the seam works for its ACTUAL purpose: the hook runs the RLS tenant-scope statement -
    `SET LOCAL <RLS_GUC> = <tenant>` via set_config(..., is_local=true) - and the value is visible
    to ORDINARY APP QUERIES in the same transaction. We read current_setting from the yielded
    session BODY (post-hook), not inside the hook, to prove app-visibility (RLS's whole premise:
    the app's later queries run under the tenant scope the hook set). RLS_GUC_NAME is referenced by
    constant (never hardcoded) so a later rename can't silently break this."""
    def hook(session):
        session.execute(
            text("SELECT set_config(:g, :v, true)"),
            {"g": RLS_GUC_NAME, "v": "tenant-abc"},
        )

    set_session_open_hook(hook)
    with session_scope(factory) as s:
        visible = s.execute(
            text("SELECT current_setting(:g, true)"), {"g": RLS_GUC_NAME}
        ).scalar()
    assert visible == "tenant-abc"


# --- a RAISING hook must NOT leak the session/connection (resiliency) ----------------------------

def test_raising_hook_does_not_leak_session_scope(factory):
    """If the installed hook RAISES (the exact bad-tenant case the seam exists for), the raise MUST
    propagate AND the connection MUST be returned to the pool. Pre-fix (applier called BEFORE the
    try) `finally: close()` never ran -> the connection the hook checked out stayed checked out ->
    recurring bad tenants exhaust the pool and stall the app. This asserts checkout returns to
    baseline and a subsequent session still works."""
    engine = factory._stoa_engine
    assert engine.pool.checkedout() == 0

    set_session_open_hook(_raising_hook_that_touched_conn)
    with pytest.raises(RuntimeError, match="bad tenant"):
        with session_scope(factory):
            pass  # never reached - hook raises at open

    assert engine.pool.checkedout() == 0  # FAILS pre-fix (connection leaked)

    # And the pool is usable: a subsequent (hook-cleared) session works.
    set_session_open_hook(None)
    with session_scope(factory) as s:
        assert s.execute(text("SELECT 1")).scalar() == 1
    assert engine.pool.checkedout() == 0


def test_raising_hook_does_not_leak_get_session(pg_url, monkeypatch):
    """Same leak guard for the FastAPI request-path session (deps.get_session)."""
    from stoa.api import deps

    engine = create_engine(pg_url, future=True)
    f = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    monkeypatch.setattr(deps, "_session_factory", f)
    try:
        assert engine.pool.checkedout() == 0

        set_session_open_hook(_raising_hook_that_touched_conn)
        gen = deps.get_session()
        with pytest.raises(RuntimeError, match="bad tenant"):
            next(gen)  # first advance runs up to the yield -> hook raises

        assert engine.pool.checkedout() == 0  # FAILS pre-fix (connection leaked)

        set_session_open_hook(None)
        gen2 = deps.get_session()
        s = next(gen2)
        assert s.execute(text("SELECT 1")).scalar() == 1
        with pytest.raises(StopIteration):
            next(gen2)
        assert engine.pool.checkedout() == 0
    finally:
        engine.dispose()


def test_raising_hook_does_not_leak_resume_job(pg_url):
    """resume_job's native `with session_factory() as s:` already closes on exception via the
    Session context-manager's __exit__, so this path was ALREADY leak-safe - this test confirms it
    (passes both pre- and post-fix), giving all three paths identical exception-safety coverage."""
    from stoa.ingest.runner import resume_job
    from stoa.models import Base

    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    f = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    try:
        assert engine.pool.checkedout() == 0
        set_session_open_hook(_raising_hook_that_touched_conn)
        with pytest.raises(RuntimeError, match="bad tenant"):
            resume_job(session_factory=f, settings=None, storage=None, converter=None, llm=None,
                       job_id=uuid.uuid4())
        assert engine.pool.checkedout() == 0  # already safe (with-block __exit__ closes)
    finally:
        engine.dispose()
