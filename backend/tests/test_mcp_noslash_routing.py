"""/mcp (NO trailing slash) must reach the MCP transport even when the SPA
catch-all is registered (the DEPLOYED condition). This is the "test what the real client does" gap
that let a live-broken endpoint pass every unit test.

THE BUG (verified live + locally). The RS discovery advertises `resource = <base>/mcp` (no trailing
slash), but the transport is mounted via `app.mount("/mcp", sub_app)` and Starlette compiles a Mount
at "/mcp" to the regex `^/mcp/(?P<path>.*)$` — which matches `/mcp/` and `/mcp/...` but NOT the bare
`/mcp`. Normally Starlette's Router 307-redirects `/mcp` → `/mcp/`, BUT on a built-SPA deploy the
GET-only SPA catch-all `@app.get("/{full_path:path}")` (registered after the mount) matches the bare
`/mcp` first:
  - a real client's POST /mcp → 405 (allow: GET) — the catch-all shadows the mount's slash-redirect;
  - a GET /mcp → 404 (the catch-all's own mcp guard).
So a real client (ChatGPT connected to the advertised no-slash `/mcp`) gets 405 and can't connect,
even though OAuth fully works. The dev/test path never caught it because static_dir is unset there,
so the catch-all is a no-op — these tests SIMULATE the deploy by pointing static_dir at a tmp dir
with an index.html, which makes create_app register the catch-all.

THE FIX (build_mcp_server/create_app): serve the transport at the bare `/mcp` DIRECTLY — a
Route("/mcp") whose ASGI endpoint replays the request into the SAME sub-app with the scope
Starlette's Mount produces for `/mcp/`. Both `/mcp` and `/mcp/` then run the identical sub-app stack
(auth middleware + Host check + transport) — no redirect for a client to (mis)follow.

follow_redirects=False everywhere so a sneaky 307 is caught as a failure, not silently followed.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from stoa.api import deps
from stoa.api.app import create_app
from stoa.models import Base, Identity as IdentityRow
from stoa.providers.llm import FakeLLM

INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                   "clientInfo": {"name": "noslash-test", "version": "1"}}}
# A streamable-HTTP client MUST accept both application/json and text/event-stream.
JSON_SSE = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture()
def spa_dir(tmp_path):
    """A built-SPA-style static dir (index.html present) so create_app registers the SPA catch-all
    — the DEPLOYED condition the dev/test path (static_dir unset) never exercises."""
    (tmp_path / "index.html").write_text("<html><body>SPA SHELL</body></html>")
    return str(tmp_path)


def _lifespan_client(app):
    """TestClient as a context manager so the app lifespan (and thus the MCP session manager) runs —
    required for any request routed into /mcp. Mirrors tests/test_mcp_mount.py."""
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[""])
    return TestClient(app)


# =========================================================================================
# none-mode (DB-FREE): the bare /mcp reaches the transport, not the SPA 405/404 shell.
# These run everywhere (no Postgres needed): none-mode create_app builds with no DB/auth, and the
# initialize/tools handshake the transport answers never touches the session_factory. We set
# STOA_MCP_ALLOWED_HOSTS="*" (the deployed edition's value, behind CloudFront) so the SDK's
# localhost-only Host check doesn't 421 the TestClient's non-localhost Host — letting us assert the
# transport's OWN response (a 200 initialize), not a Host-check reject.
# =========================================================================================

def _configure_none_with_spa(monkeypatch, spa_dir):
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    monkeypatch.setattr(deps._settings, "static_dir", spa_dir, raising=False)
    monkeypatch.setattr(deps._settings, "mcp_allowed_hosts", "*", raising=False)


def test_post_mcp_no_slash_reaches_transport_none_mode(monkeypatch, spa_dir):
    # FAIL-FIRST: pre-fix the SPA catch-all shadows the mount's slash-redirect → POST /mcp is 405
    # (allow: GET). Post-fix the bare-path route reaches the transport → a real 200 initialize.
    _configure_none_with_spa(monkeypatch, spa_dir)
    app = create_app()
    with _lifespan_client(app) as c:
        r = c.post("/mcp", headers=JSON_SSE, json=INIT, follow_redirects=False)
    assert r.status_code == 200, (
        f"POST /mcp (no slash) should reach the transport, got {r.status_code} "
        f"(allow={r.headers.get('allow')}): {r.text[:200]}")
    assert "protocolVersion" in r.text  # a real initialize result, NOT the SPA shell / a 405


def test_post_mcp_with_slash_still_works_none_mode(monkeypatch, spa_dir):
    # Regression: the existing /mcp/ path is unchanged (the mount still serves it).
    _configure_none_with_spa(monkeypatch, spa_dir)
    app = create_app()
    with _lifespan_client(app) as c:
        r = c.post("/mcp/", headers=JSON_SSE, json=INIT, follow_redirects=False)
    assert r.status_code == 200, f"POST /mcp/ regressed: {r.status_code}: {r.text[:200]}"
    assert "protocolVersion" in r.text


def test_get_mcp_no_slash_reaches_transport_none_mode(monkeypatch, spa_dir):
    # GET is the SSE handshake. FAIL-FIRST: pre-fix GET /mcp → 404 (the catch-all's mcp guard).
    # Post-fix it reaches the transport (a JSON-RPC error, e.g. 400 "Missing session ID"), never the
    # SPA shell and never 404.
    _configure_none_with_spa(monkeypatch, spa_dir)
    app = create_app()
    with _lifespan_client(app) as c:
        r_no = c.get("/mcp", headers={"Accept": "text/event-stream"}, follow_redirects=False)
        r_sl = c.get("/mcp/", headers={"Accept": "text/event-stream"}, follow_redirects=False)
    for path, r in (("/mcp", r_no), ("/mcp/", r_sl)):
        assert r.status_code != 404, f"GET {path} did not reach the transport (404): {r.text[:120]}"
        assert "SPA SHELL" not in r.text, f"GET {path} was masked as the SPA shell"
        assert "jsonrpc" in r.text, f"GET {path} did not reach the JSON-RPC transport: {r.text[:120]}"


def test_delete_mcp_no_slash_reaches_transport_none_mode(monkeypatch, spa_dir):
    # DELETE terminates a streamable-HTTP session. FAIL-FIRST: pre-fix DELETE /mcp → 405 (allow:
    # GET). Post-fix it reaches the transport (a JSON-RPC error, never a 405 from the SPA catch-all).
    _configure_none_with_spa(monkeypatch, spa_dir)
    app = create_app()
    with _lifespan_client(app) as c:
        r = c.request("DELETE", "/mcp", headers=JSON_SSE, follow_redirects=False)
    assert r.status_code != 405, f"DELETE /mcp still 405 (SPA-shadowed): {r.text[:120]}"
    assert r.status_code != 404 and "SPA SHELL" not in r.text
    assert "jsonrpc" in r.text, f"DELETE /mcp did not reach the transport: {r.text[:120]}"


def test_spa_client_route_still_served(monkeypatch, spa_dir):
    # The fix must not break SPA serving: a real client-side route still returns the index shell.
    _configure_none_with_spa(monkeypatch, spa_dir)
    app = create_app()
    with _lifespan_client(app) as c:
        r = c.get("/some/spa/route", follow_redirects=False)
    assert r.status_code == 200 and "SPA SHELL" in r.text


# =========================================================================================
# auth mode, AS active (DB-backed): the bare /mcp is auth-gated (401, not 405) and a token minted
# for the advertised resource `<base>/mcp` (no slash) authenticates on BOTH /mcp and /mcp/.
# Skips cleanly without Postgres (pg_url fixture).
# =========================================================================================

BASE = "https://demo.example.com"
RESOURCE = f"{BASE}/mcp"


def _make_as_app(pg_url, monkeypatch, spa_dir):
    """Build an AS-active app WITH the SPA catch-all registered (static_dir set), wired to a fresh
    test DB. Returns (app, factory). Mirrors the oauth_as_client fixture + adds static_dir and the
    "*" Host allowlist (deployed posture) so a request can reach the transport past the Host check."""
    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    for _k, _v in dict(auth_mode="oidc", auth_session_secret="x" * 32,
                       auth_oidc_issuer="https://issuer.example.com",
                       auth_oidc_client_id="testclient",  # boot guard B: legacy path needs a client id
                       auth_public_origin=BASE,
                       oauth_as_enabled=True,
                       static_dir=spa_dir,
                       mcp_allowed_hosts="*").items():
        monkeypatch.setattr(deps._settings, _k, _v, raising=False)
    monkeypatch.setattr("stoa.api.deps._session_factory", factory)
    app = create_app()
    return app, factory, engine


def test_post_mcp_no_slash_is_auth_gated_not_405(pg_url, monkeypatch, spa_dir):
    # FAIL-FIRST: pre-fix POST /mcp (no bearer) → 405 (SPA catch-all shadows the mount). Post-fix it
    # reaches the auth-wrapped transport → 401 (auth-gated), exactly like /mcp/. NOT 405, NOT the SPA.
    app, _factory, engine = _make_as_app(pg_url, monkeypatch, spa_dir)
    try:
        with _lifespan_client(app) as c:
            r_no = c.post("/mcp", headers=JSON_SSE, json=INIT, follow_redirects=False)
            r_sl = c.post("/mcp/", headers=JSON_SSE, json=INIT, follow_redirects=False)
        assert r_no.status_code == 401, (
            f"POST /mcp should be auth-gated (401), got {r_no.status_code} "
            f"(allow={r_no.headers.get('allow')}): {r_no.text[:200]}")
        assert r_sl.status_code == 401, f"POST /mcp/ regressed: {r_sl.status_code}"
    finally:
        engine.dispose()


def test_audience_bound_token_authenticates_on_both_paths(pg_url, monkeypatch, spa_dir):
    # THE AUDIENCE INVARIANT (RFC 8707): a token minted for the advertised resource `<base>/mcp` (no
    # slash) must authenticate on BOTH /mcp and /mcp/ — the fix serves both paths WITHOUT changing
    # what's advertised or how tokens are audience-bound. Post-fix both reach the transport → 200
    # initialize. Pre-fix /mcp is 405 (never reaches auth), so this fails-first on the no-slash path.
    from stoa.oauth.tokens import issue_token_pair
    app, factory, engine = _make_as_app(pg_url, monkeypatch, spa_dir)
    try:
        with factory() as s:
            me = IdentityRow(subject="oidc|noslash", email="noslash@x.io", is_owner=True)
            s.add(me)
            s.flush()
            pair = issue_token_pair(s, owner_id=me.id, client_id="cid", scope="read",
                                    resource=RESOURCE, access_ttl=3600)
            s.commit()
        auth = {**JSON_SSE, "Authorization": f"Bearer {pair.access_token}"}
        with _lifespan_client(app) as c:
            r_no = c.post("/mcp", headers=auth, json=INIT, follow_redirects=False)
            r_sl = c.post("/mcp/", headers=auth, json=INIT, follow_redirects=False)
        for path, r in (("/mcp", r_no), ("/mcp/", r_sl)):
            assert r.status_code == 200, (
                f"audience-bound token failed on {path}: {r.status_code} "
                f"(allow={r.headers.get('allow')}): {r.text[:200]}")
            assert "protocolVersion" in r.text, f"{path} did not return a real initialize result"
    finally:
        engine.dispose()
