"""/mcp mounted on the FastAPI app (Streamable HTTP + auth + RFC 9728 discovery).

Covers the properties the mount must hold:
  1. The MCP sub-app is reachable under /mcp in the default (none) mode — a POST is NOT the
     SPA-catchall 404 (the mount takes precedence, and its session manager is live).
  2. In an auth mode the RFC 9728 protected-resource-metadata doc is served at the ORIGIN ROOT
     (Layer 1.5) — this is what advertises the resource so a client can discover how to
     authenticate.
  3. In none-mode there is NO .well-known discovery doc (nothing to advertise), and the SPA
     catch-all does not shadow /mcp or /.well-known.

Note on the lifespan: the SDK's Streamable-HTTP transport only works once
`_mcp.session_manager.run()` has been entered — which happens in the app lifespan. A plain
`TestClient(app)` does NOT run the lifespan; it must be used as a context manager. So the tests
that route a request INTO /mcp enter the lifespan (mirroring a real server); the pure discovery-doc
GETs hit a static parent-app route and don't need it.
"""

from fastapi.testclient import TestClient

from stoa.api import deps
from stoa.api.app import create_app
from stoa.providers.llm import FakeLLM


def _lifespan_client(app):
    """A TestClient used as a context manager so the app lifespan (and thus the MCP session
    manager) is actually running — required for any request routed to /mcp."""
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[""])
    return TestClient(app)


def test_app_mounts_mcp():
    # The mounted MCP app is reachable under /mcp (a POST → not the SPA-catchall 404). It may
    # return a transport-level status (e.g. 400/421/406) since we send a minimal body, but the key
    # property is that routing reaches the mounted sub-app rather than the SPA 404.
    app = create_app()
    with _lifespan_client(app) as c:
        r = c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert r.status_code != 404


def test_protected_resource_metadata_served_when_auth_on(monkeypatch):
    # With auth on, the RFC 9728 discovery doc is served (Layer 1.5), advertising only what exists.
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    monkeypatch.setattr(deps._settings, "auth_session_secret", "x" * 32, raising=False)
    # oidc mode is fail-closed: create_app()'s validate_auth_config requires an issuer (+ the
    # redirect URL, empty here, is exempt from the https check because its scheme is "") AND a client
    # id (boot guard B builds the provider registry at boot), so set both.
    monkeypatch.setattr(deps._settings, "auth_oidc_issuer", "https://issuer.example.com",
                        raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_client_id", "testclient", raising=False)
    app = create_app()
    c = TestClient(app)
    # RFC 9728 §3.1 inserts /.well-known/oauth-protected-resource BEFORE the resource path, so a
    # resource at /mcp is advertised at /.well-known/oauth-protected-resource/mcp (verified against
    # the SDK's build_resource_metadata_url), served at the origin root by the parent app.
    r = c.get("/.well-known/oauth-protected-resource/mcp")
    paths = [getattr(rt, "path", "") for rt in app.routes]
    assert r.status_code == 200, f"discovery not served; routes={paths}"
    body = r.json()
    # It advertises exactly the mounted resource — nothing that doesn't exist.
    assert body["resource"].rstrip("/").endswith("/mcp")


def test_no_discovery_metadata_in_none_mode():
    # none-mode has no AuthSettings → no .well-known doc (correct: there's nothing to advertise),
    # and the SPA catch-all must not fabricate one as the SPA shell.
    app = create_app()
    c = TestClient(app)
    r = c.get("/.well-known/oauth-protected-resource/mcp")
    assert r.status_code == 404
