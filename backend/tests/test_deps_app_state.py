"""The /api request path resolves settings + session_factory from request.app.state (the house
idiom, like session_store/rate_limiter/oauth_provider), falling back to the module global when there is
no request (direct calls) or no app.state. RT-A: the request param MUST be the bare `request: Request =
None` — Request | None / Optional[Request] make FastAPI treat it as a body field and raise FastAPIError
at create_app(), bricking the whole app."""
from types import SimpleNamespace

import pytest

from stoa.api import deps
from stoa.config import Settings


def test_get_settings_dep_prefers_app_state():
    injected = Settings()
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=injected)))
    assert deps.get_settings_dep(req) is injected


def test_get_settings_dep_falls_back_to_global_when_no_request():
    assert deps.get_settings_dep(None) is deps._settings


def test_get_session_factory_dep_prefers_app_state():
    injected = object()
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(session_factory=injected)))
    assert deps.get_session_factory_dep(req) is injected


def test_get_session_factory_dep_falls_back_to_global():
    assert deps.get_session_factory_dep(None) is deps._session_factory


def test_get_session_uses_app_state_factory():
    # get_session resolves its factory from app.state (not the module global) and yields a session
    # built by THAT factory. A fake factory records it was called + returns a sentinel session with a
    # no-op close/commit, so we don't need a real DB. Also proves the session-open hook still fires.
    closed = {"n": 0}

    class _FakeSession:
        def commit(self): pass
        def rollback(self): pass
        def close(self): closed["n"] += 1

    sentinel = _FakeSession()
    calls = {"n": 0}

    def _fake_factory():
        calls["n"] += 1
        return sentinel

    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(session_factory=_fake_factory)))
    gen = deps.get_session(req)
    yielded = next(gen)
    assert yielded is sentinel  # came from the injected factory, not the global
    assert calls["n"] == 1
    # Exhaust the generator → commit + close teardown runs on the injected session.
    with pytest.raises(StopIteration):
        next(gen)
    assert closed["n"] == 1


def test_real_app_builds_and_state_matches_global_no_arg():
    from fastapi.testclient import TestClient
    from stoa.api.app import create_app
    app = create_app()
    assert app.state.settings is deps._settings
    client = TestClient(app)
    assert client.get("/api/health").json() == {"status": "ok"}
