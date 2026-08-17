from urllib.parse import parse_qs, urlsplit

import pytest

from stoa.auth.logout import build_idp_logout_url

ORIGIN = "https://demo.example"


def _q(url):
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def test_standard_oidc_uses_end_session_endpoint_with_post_logout_redirect_uri():
    md = {"end_session_endpoint": "https://idp.example/logout"}
    url = build_idp_logout_url(metadata=md, client_id="cid", public_origin=ORIGIN,
                               cognito_logout_url="https://ignored/logout")
    assert url.startswith("https://idp.example/logout?")
    q = _q(url)
    assert q["post_logout_redirect_uri"] == ORIGIN + "/"
    assert q["client_id"] == "cid"


def test_cognito_fallback_when_no_end_session_endpoint():
    url = build_idp_logout_url(metadata={"issuer": "x"}, client_id="cid", public_origin=ORIGIN,
                               cognito_logout_url="https://pool.auth.us-west-2.amazoncognito.com/logout")
    assert url.startswith("https://pool.auth.us-west-2.amazoncognito.com/logout?")
    q = _q(url)
    assert q["logout_uri"] == ORIGIN + "/"          # Cognito's non-standard param name
    assert q["client_id"] == "cid"
    assert "post_logout_redirect_uri" not in q      # NOT the RFC name for Cognito


def test_none_when_neither_available():
    assert build_idp_logout_url(metadata={"issuer": "x"}, client_id="cid",
                                public_origin=ORIGIN, cognito_logout_url="") is None
    assert build_idp_logout_url(metadata=None, client_id="cid",
                                public_origin=ORIGIN, cognito_logout_url="") is None


def test_never_raises_on_missing_inputs():
    assert build_idp_logout_url(metadata=None, client_id="", public_origin="",
                                cognito_logout_url="") is None


def test_origin_is_urlencoded_and_fixed():
    md = {"end_session_endpoint": "https://idp.example/logout"}
    url = build_idp_logout_url(metadata=md, client_id="c", public_origin="https://d.example",
                               cognito_logout_url="")
    # the return target is the app root, urlencoded into the query (no raw ':' '/' breaking the param)
    assert "post_logout_redirect_uri=https%3A%2F%2Fd.example%2F" in url


def test_cognito_end_session_endpoint_uses_logout_uri_not_post_logout_redirect_uri():
    # THE LIVE BUG: Cognito's OIDC discovery DOES publish end_session_endpoint, and it
    # points at the managed-login /logout — which requires `logout_uri` (or redirect_uri) + client_id
    # and does NOT accept the RFC `post_logout_redirect_uri`. So a Cognito endpoint arriving via the
    # standard metadata path must STILL use Cognito's param name, or /logout errors "Required
    # parameters missing". Detect the Cognito flavor by host (*.amazoncognito.com).
    md = {"end_session_endpoint":
          "https://stoa-123-us-west-2.auth.us-west-2.amazoncognito.com/logout"}
    url = build_idp_logout_url(metadata=md, client_id="cid", public_origin=ORIGIN, cognito_logout_url="")
    q = _q(url)
    assert q["logout_uri"] == ORIGIN + "/"          # Cognito's param name
    assert "post_logout_redirect_uri" not in q       # NOT the RFC name Cognito rejects
    assert q["client_id"] == "cid"


def test_standard_end_session_endpoint_still_uses_rfc_post_logout_redirect_uri():
    # A genuinely spec-compliant IdP (Keycloak/Okta/…) must keep the RFC param — sending logout_uri
    # to them would break. The discriminator is the endpoint flavor (Cognito host), not its presence.
    md = {"end_session_endpoint": "https://keycloak.example/realms/x/protocol/openid-connect/logout"}
    url = build_idp_logout_url(metadata=md, client_id="cid", public_origin=ORIGIN, cognito_logout_url="")
    q = _q(url)
    assert q["post_logout_redirect_uri"] == ORIGIN + "/"
    assert "logout_uri" not in q


@pytest.mark.parametrize("bad_endpoint", [
    "javascript:alert(1)", "data:text/html,x", "http://idp.example/logout",  # off-scheme / plain http
    "//idp.example/logout", "ftp://x/logout", "idp.example/logout",
])
def test_off_scheme_base_url_is_rejected(bad_endpoint):
    # Hardening (red-team #1): the base logout URL (end_session_endpoint from IdP metadata, or the
    # configured cognito_logout_url) is navigated to via window.location.assign on the client. A
    # compromised/misconfigured IdP publishing a `javascript:`/non-https base must NOT be handed to
    # the browser. Require https:// on the resolved base → else None (safe local logout). (Requires
    # control of the trust root to trigger, so belt-and-suspenders, not an escalation — but cheap.)
    assert build_idp_logout_url(metadata={"end_session_endpoint": bad_endpoint}, client_id="c",
                                public_origin=ORIGIN, cognito_logout_url="") is None
    assert build_idp_logout_url(metadata={}, client_id="c", public_origin=ORIGIN,
                                cognito_logout_url=bad_endpoint) is None


def test_end_session_endpoint_with_existing_query_string_no_double_question_mark():
    # Hardening (review #2): some IdPs publish an end_session_endpoint that already carries a query
    # (e.g. a tenant hint). Appending "?{q}" would produce a malformed double-`?`. Use `&` when the
    # base already has a query, mirroring the Cognito path's care. The RFC params must still parse.
    md = {"end_session_endpoint": "https://idp.example/logout?tenant=acme"}
    url = build_idp_logout_url(metadata=md, client_id="c", public_origin=ORIGIN, cognito_logout_url="")
    assert url.count("?") == 1                       # single query delimiter
    q = _q(url)
    assert q["tenant"] == "acme"                      # the pre-existing param survives
    assert q["post_logout_redirect_uri"] == ORIGIN + "/"
    assert q["client_id"] == "c"


# --- Route tests (oidc-mode app; metadata monkeypatched) ---------------------------------------
# The oidc_client fixture (copied from test_auth_login_return_to.py) builds a real oidc-mode app but
# performs NO login, so the POST /auth/logout carries no session cookie. csrf_protect exempts a
# cookie-less unsafe request (that's the bearer/PAT path — an attacker can't forge Authorization
# cross-site), so the bare POST runs the handler and returns the JSON we assert on.


@pytest.fixture()
def oidc_client(pg_url, monkeypatch):
    """A TestClient on a REAL oidc-mode app (SessionMiddleware + build_oauth available), DB-backed.
    Mirrors test_auth_login_return_to.py's oidc_client so the two logout-route tests share its shape."""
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
    # Ensure the Cognito fallback is off unless a test explicitly configures it.
    monkeypatch.setattr(deps._settings, "auth_oidc_logout_url", "", raising=False)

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
    client = TestClient(app, base_url="https://testserver")
    client.follow_redirects = False
    yield client, monkeypatch
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    engine.dispose()


def test_logout_returns_standard_end_session_url(oidc_client):
    client, monkeypatch = oidc_client
    from authlib.integrations.starlette_client import StarletteOAuth2App
    async def _md(self):
        return {"end_session_endpoint": "https://idp.example/logout"}
    monkeypatch.setattr(StarletteOAuth2App, "load_server_metadata", _md, raising=True)
    r = client.post("/api/auth/logout")
    assert r.status_code == 200
    url = r.json()["logout_url"]
    assert url.startswith("https://idp.example/logout?") and "post_logout_redirect_uri=" in url


def test_logout_ignores_attacker_supplied_return_target(oidc_client):
    # Regression lock (red-team #3): the post-logout return target is ALWAYS the server-configured
    # public origin — a request query/header must NOT move it. Throw the usual open-redirect inputs at
    # the route (a `next`/`redirect` param + a spoofed X-Forwarded-Host/Origin) and assert the emitted
    # logout_url's post_logout_redirect_uri is STILL the configured origin, never the attacker host.
    from urllib.parse import parse_qs, urlsplit
    from authlib.integrations.starlette_client import StarletteOAuth2App
    async def _md(self):
        return {"end_session_endpoint": "https://idp.example/logout"}
    monkeypatch = oidc_client[1]
    monkeypatch.setattr(StarletteOAuth2App, "load_server_metadata", _md, raising=True)
    client = oidc_client[0]
    r = client.post("/api/auth/logout?next=https://evil.example&redirect_uri=https://evil.example",
                    headers={"X-Forwarded-Host": "evil.example", "Origin": "https://evil.example"})
    assert r.status_code == 200
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.json()["logout_url"]).query).items()}
    assert "evil.example" not in q["post_logout_redirect_uri"]
    # configured redirect is https://example.cloudfront.net/api/auth/callback → origin cloudfront.net
    assert q["post_logout_redirect_uri"] == "https://example.cloudfront.net/"


def test_logout_cognito_fallback_when_configured(oidc_client):
    client, monkeypatch = oidc_client
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_oidc_logout_url",
                        "https://pool.auth.us-west-2.amazoncognito.com/logout", raising=False)
    from authlib.integrations.starlette_client import StarletteOAuth2App
    async def _md(self):
        return {"issuer": "x"}                     # no end_session_endpoint
    monkeypatch.setattr(StarletteOAuth2App, "load_server_metadata", _md, raising=True)
    r = client.post("/api/auth/logout")
    assert "amazoncognito.com/logout?" in r.json()["logout_url"]
    assert "logout_uri=" in r.json()["logout_url"]


def test_logout_local_only_when_metadata_load_fails(oidc_client):
    client, monkeypatch = oidc_client
    from authlib.integrations.starlette_client import StarletteOAuth2App
    async def _boom(self):
        raise RuntimeError("network")
    monkeypatch.setattr(StarletteOAuth2App, "load_server_metadata", _boom, raising=True)
    r = client.post("/api/auth/logout")
    assert r.status_code == 200 and r.json()["logout_url"] == ""   # degrades, never 500


def test_logout_none_mode_returns_empty_logout_url(client_db):
    # none-mode has no IdP session to end + no csrf/session — the route still returns JSON.
    r = client_db.post("/auth/logout")
    assert r.status_code == 200 and r.json()["logout_url"] == ""
