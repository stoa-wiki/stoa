import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from stoa.models import Base


class _ApiPrefixClient:
    """Wraps a TestClient so request paths starting with '/' are issued under '/api'.

    Keeps the ~100 existing API tests readable (they call '/brains', '/health', …) while
    actually exercising the real '/api/...' contract. Absolute http URLs pass through
    unchanged. This is the single seam for the /api migration.

    Pass root-relative paths WITHOUT a leading '/api' (just '/brains'); the wrapper adds it.
    Hand-writing '/api/...' into a wrapped call would double-prefix to '/api/api/...'."""

    def __init__(self, client):
        self._c = client

    def _p(self, url):
        return f"/api{url}" if isinstance(url, str) and url.startswith("/") else url

    def get(self, url, **kw): return self._c.get(self._p(url), **kw)
    def post(self, url, **kw): return self._c.post(self._p(url), **kw)
    def put(self, url, **kw): return self._c.put(self._p(url), **kw)
    def patch(self, url, **kw): return self._c.patch(self._p(url), **kw)
    def delete(self, url, **kw): return self._c.delete(self._p(url), **kw)

    def request(self, method, url, **kw):
        # Generic verb dispatch (used by parametrized route-matrix tests); prefix like the rest.
        return self._c.request(method, self._p(url), **kw)

    def stream(self, method, url, **kw):
        # SSE chat tests call client.stream("POST", "/brains/.../ask/stream"); the url is the
        # second positional arg, so prefix it the same way the verb methods do.
        return self._c.stream(method, self._p(url), **kw)

    def __getattr__(self, name):
        # Anything we didn't wrap (e.g. the _stoa_* handles, context-manager use) falls through.
        # Guard `_c` so a half-built instance (deepcopy/unpickle/debugger) raises cleanly
        # instead of recursing: __getattr__ fires only on misses, and `_c` lives in __dict__.
        if name == "_c":
            raise AttributeError(name)
        return getattr(self._c, name)


@pytest.fixture(scope="session")
def pg_url() -> str:
    """A Postgres+pgvector connection URL for DB-backed tests.

    Resolution order:
    1. STOA_TEST_DATABASE_URL — point tests at a real Postgres/Aurora (no Docker).
    2. Docker testcontainers — spin up an ephemeral pgvector container, if Docker is up.
    3. Otherwise skip — keeps the suite green without a database available.
    """
    explicit = os.environ.get("STOA_TEST_DATABASE_URL")
    if explicit:
        yield explicit
        return

    try:
        from testcontainers.postgres import PostgresContainer
    except ImportError:
        pytest.skip("no STOA_TEST_DATABASE_URL and testcontainers not installed")

    try:
        with PostgresContainer("pgvector/pgvector:pg17", driver="psycopg") as pg:
            yield pg.get_connection_url()
    except Exception as exc:  # Docker daemon unreachable, image pull failure, etc.
        pytest.skip(f"no reachable database for DB-backed tests: {exc}")


@pytest.fixture()
def db_session(pg_url) -> Session:
    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s
    engine.dispose()


@pytest.fixture()
def api_client():
    """TestClient with the FakeLLM injected; DB session uses the configured database.
    For pure validation/wiring tests that don't depend on persisted data."""
    from fastapi.testclient import TestClient
    from stoa.api.app import create_app
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM

    app = create_app()
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[""])
    return _ApiPrefixClient(TestClient(app))


@pytest.fixture()
def client_db(pg_url):
    """TestClient wired to a real (testcontainers/STOA_TEST_DATABASE_URL) Postgres.
    Skips when no database is reachable (pg_url fixture handles the skip)."""
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker, Session
    from stoa.api.app import create_app
    from stoa.api import deps
    from stoa.models import Base

    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)

    def _session_override():
        s = factory()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    app = create_app()
    app.dependency_overrides[deps.get_session] = _session_override
    # Background ingest jobs open their own session from the factory (the request session is
    # closed by the time they run), so point that factory at the test engine too.
    app.dependency_overrides[deps.get_session_factory_dep] = lambda: factory
    raw = TestClient(app)
    raw._stoa_engine = engine  # for optional inspection
    raw._stoa_app = app  # explicit handle for dependency-override in tests
    raw._stoa_session_factory = factory  # for direct runner/reporter tests
    yield _ApiPrefixClient(raw)
    engine.dispose()


@pytest.fixture()
def oauth_as_client(pg_url, monkeypatch):
    """A TestClient for an app with the OAuth 2.1 AS ACTIVE, wired to a real test DB.

    Sets the minimal AS-active config (oauth_as_enabled + auth_mode=oidc + a session secret + an
    issuer + a fixed public origin) and points BOTH the request session AND the module-level
    session factory (which build_mcp_server closes the provider over) at the test engine, so the AS
    /register→DB path actually persists. Yields (client, factory) so a test can inspect stored rows.
    monkeypatch auto-restores deps._settings + deps._session_factory after the test."""
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker, Session
    from stoa.api import deps
    from stoa.api.app import create_app
    from stoa.models import Base
    from stoa.providers.llm import FakeLLM

    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)

    for _k, _v in dict(auth_mode="oidc", auth_session_secret="x" * 32,
                       auth_oidc_issuer="https://issuer.example.com",
                       auth_oidc_client_id="testclient",  # boot guard B: legacy path needs a client id too
                       auth_public_origin="https://demo.example.com",
                       oauth_as_enabled=True).items():
        monkeypatch.setattr(deps._settings, _k, _v, raising=False)
    monkeypatch.setattr("stoa.api.deps._session_factory", factory)

    app = create_app()
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[""])
    client = TestClient(app)
    client._stoa_engine = engine
    client._stoa_factory = factory
    yield client, factory
    engine.dispose()


@pytest.fixture()
def require_eval():
    """Skip a test unless RUN_EVAL=1 (mirrors the integration/RUN_INTEGRATION idiom).
    Real-provider eval tests depend on it so the default suite stays fast + green."""
    if os.environ.get("RUN_EVAL") != "1":
        pytest.skip("real-provider eval; set RUN_EVAL=1 to run")
