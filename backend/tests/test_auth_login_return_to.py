import pytest


@pytest.fixture()
def oidc_client(pg_url, monkeypatch):
    """A TestClient on a REAL oidc-mode app (so SessionMiddleware + request.session exist), with the
    OIDC round-trip stubbed. DB-backed (identity persistence in the callback needs a session)."""
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker, Session
    from stoa.api import deps
    from stoa.models import Base

    # oidc settings BEFORE create_app so SessionMiddleware is installed.
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_issuer",
                        "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_test", raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_client_id", "testclient", raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_client_secret", "secret", raising=False)
    monkeypatch.setattr(deps._settings, "auth_session_secret", "x" * 40, raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_redirect_url",
                        "https://example.cloudfront.net/api/auth/callback", raising=False)

    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine); Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)

    def _session_override():
        s = factory()
        try:
            yield s; s.commit()
        except Exception:
            s.rollback(); raise
        finally:
            s.close()

    from stoa.api.app import create_app
    app = create_app()
    app.dependency_overrides[deps.get_session] = _session_override

    # The callback's Task-8 id_token hardening (secure_id_token_options) loads discovery metadata
    # before the token exchange. These tests stub the exchange itself, so supply the metadata seam
    # offline too (content is inert — authorize_access_token is stubbed and ignores the derived
    # claims_options), else the callback does a real network fetch and every case fails.
    from authlib.integrations.starlette_client import StarletteOAuth2App

    async def _fake_metadata(self):
        return {"issuer": "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_test",
                "id_token_signing_alg_values_supported": ["RS256"]}

    monkeypatch.setattr(StarletteOAuth2App, "load_server_metadata", _fake_metadata, raising=True)
    # base_url=https so the Secure session cookie (SessionMiddleware https_only=True) set on /login
    # is resent on /callback — over http the TestClient (httpx) drops the secure cookie and the
    # stashed `next` never reaches the callback. This mirrors the real deployment (HTTPS/CloudFront).
    client = TestClient(app, base_url="https://testserver")
    # follow_redirects=False so we can assert the Location header the callback returns.
    client.follow_redirects = False
    yield client, monkeypatch
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    engine.dispose()


def _stub_callback(monkeypatch, sub="user-1", email="u@example.com"):
    """Stub authlib's token exchange so /auth/callback runs without a real IdP. `**kwargs` absorbs the
    Task-8 claims_options the hardened callback now passes to authorize_access_token."""
    async def _fake_token(self, request, **kwargs):
        return {"userinfo": {"sub": sub, "email": email, "name": "U"}}
    from authlib.integrations.starlette_client import StarletteOAuth2App
    monkeypatch.setattr(StarletteOAuth2App, "authorize_access_token", _fake_token, raising=True)


def test_callback_redirects_to_stashed_next(oidc_client):
    client, monkeypatch = oidc_client
    _stub_callback(monkeypatch)
    # Seed the session `next` the way /auth/login would, by driving login with a next param. We stub
    # authorize_redirect to NOT hit a real IdP but still let SessionMiddleware persist request.session.
    async def _fake_redirect(self, request, redirect_uri, **kw):
        from starlette.responses import RedirectResponse
        return RedirectResponse(url="https://idp.example/authorize")
    from authlib.integrations.starlette_client import StarletteOAuth2App
    monkeypatch.setattr(StarletteOAuth2App, "authorize_redirect", _fake_redirect, raising=True)

    # 1) login with a safe next → server stashes it in the (cookie-persisted) session.
    r1 = client.get("/api/auth/login", params={"next": "/brains/abc?upload=1"})
    assert r1.status_code in (302, 307)
    # 2) callback → must redirect to the stashed next, not "/".
    r2 = client.get("/api/auth/callback", params={"state": "x", "code": "y"})
    assert r2.status_code in (302, 303, 307)
    assert r2.headers["location"] == "/brains/abc?upload=1"


def test_callback_rejects_unsafe_next_falls_back_to_root(oidc_client):
    client, monkeypatch = oidc_client
    _stub_callback(monkeypatch)
    async def _fake_redirect(self, request, redirect_uri, **kw):
        from starlette.responses import RedirectResponse
        return RedirectResponse(url="https://idp.example/authorize")
    from authlib.integrations.starlette_client import StarletteOAuth2App
    monkeypatch.setattr(StarletteOAuth2App, "authorize_redirect", _fake_redirect, raising=True)

    client.get("/api/auth/login", params={"next": "//evil.com"})   # unsafe → stored as "/"
    r = client.get("/api/auth/callback", params={"state": "x", "code": "y"})
    assert r.headers["location"] == "/"


def test_callback_without_next_defaults_to_root(oidc_client):
    client, monkeypatch = oidc_client
    _stub_callback(monkeypatch)
    r = client.get("/api/auth/callback", params={"state": "x", "code": "y"})
    assert r.headers["location"] == "/"


def test_callback_login_failure_ignores_next_and_goes_to_auth_error(oidc_client):
    # A login FAILURE must still land on /?auth_error=login_failed — the `next` is ignored
    # on the error path (only the SUCCESS redirect honors return-to). Regression-locks the untouched
    # error branches so a future edit can't accidentally start honoring a stashed next on failure
    # (which would let an attacker chain a forced-login-failure into their return-to).
    client, monkeypatch = oidc_client
    from authlib.integrations.starlette_client import StarletteOAuth2App, OAuthError

    async def _fail_token(self, request, **kwargs):
        raise OAuthError(error="access_denied", description="nope")
    monkeypatch.setattr(StarletteOAuth2App, "authorize_access_token", _fail_token, raising=True)

    async def _fake_redirect(self, request, redirect_uri, **kw):
        from starlette.responses import RedirectResponse
        return RedirectResponse(url="https://idp.example/authorize")
    monkeypatch.setattr(StarletteOAuth2App, "authorize_redirect", _fake_redirect, raising=True)

    client.get("/api/auth/login", params={"next": "/brains/abc?upload=1"})   # stash a safe next
    r = client.get("/api/auth/callback", params={"state": "x", "code": "y"})
    assert r.headers["location"] == "/?auth_error=login_failed"
