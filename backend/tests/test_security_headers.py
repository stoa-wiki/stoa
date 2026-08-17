"""Backend security hardening (out of the live auth red-team).

The hardening (security response headers, /api Cache-Control: no-store, docs-off) applies ONLY when
auth is enabled (auth_mode != "none"). The default local single-user path (auth_mode="none") MUST
stay byte-identical to before — so every "oidc-mode adds X" test is paired with a "none-mode does NOT
add X" assertion guarding that invariant.

These decisions (middleware registration, the FastAPI() docs_url/openapi_url, the CORS
allow_credentials value) are all taken at create_app() time keyed off settings.auth_mode, so an
oidc-mode test must build a FRESH app in oidc mode — mirroring test_create_app_boots_in_oidc_mode —
not monkeypatch auth_mode onto an already-built (none-mode) app. No DB is needed: /api/health and
/docs respond without one.
"""

from fastapi.testclient import TestClient

from stoa.api import deps

# Exact expected values (asserted verbatim — a drift in any of these weakens the posture silently).
EXPECTED_HEADERS = {
    "strict-transport-security": "max-age=63072000; includeSubDomains; preload",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "strict-origin-when-cross-origin",
    "permissions-policy": "camera=(), microphone=(), geolocation=()",
}


def _oidc_app(monkeypatch):
    """Build the REAL app in oidc mode (so create_app() takes the auth-mode branches) and return it.
    Sets exactly the oidc config validate_auth_config() demands to boot (session secret, issuer,
    client id, https redirect). No DB call is made by the endpoints these tests hit."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_issuer",
                        "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_mJcA5sHgc",
                        raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_client_id", "testclient", raising=False)
    monkeypatch.setattr(deps._settings, "auth_session_secret", "x" * 40, raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_redirect_url",
                        "https://example.cloudfront.net/api/auth/callback", raising=False)
    from stoa.api.app import create_app
    return create_app()


def _oidc_client(monkeypatch) -> TestClient:
    """The oidc app wrapped in a TestClient (raise_server_exceptions default)."""
    return TestClient(_oidc_app(monkeypatch))


def _none_client() -> TestClient:
    """Build the app in the default none mode (no monkeypatching). This is the invariant baseline."""
    from stoa.api.app import create_app
    return TestClient(create_app())


# --- Sub-task A: security response headers (auth modes only) ---

def test_oidc_mode_sets_all_security_headers(monkeypatch):
    r = _oidc_client(monkeypatch).get("/api/health")
    assert r.status_code == 200
    for name, value in EXPECTED_HEADERS.items():
        assert r.headers.get(name) == value, f"{name} expected {value!r}, got {r.headers.get(name)!r}"


def test_oidc_mode_csp_is_the_balanced_policy(monkeypatch):
    r = _oidc_client(monkeypatch).get("/api/health")
    csp = r.headers.get("content-security-policy")
    assert csp is not None
    # The load-bearing directives from the locked balanced policy.
    assert "frame-ancestors 'none'" in csp
    assert "style-src 'self' 'unsafe-inline'" in csp
    assert "connect-src 'self'" in csp
    assert "default-src 'self'" in csp
    assert "object-src 'none'" in csp
    assert "base-uri 'self'" in csp
    # script-src must NOT be loosened — the whole point of the balanced policy.
    assert "script-src 'self'" in csp
    assert "'unsafe-eval'" not in csp
    # style-src carries unsafe-inline (framer-motion), but script-src must not.
    script_directive = next(d for d in csp.split(";") if d.strip().startswith("script-src"))
    assert "'unsafe-inline'" not in script_directive


def test_oidc_mode_overrides_server_header(monkeypatch):
    r = _oidc_client(monkeypatch).get("/api/health")
    assert r.headers.get("server") == "stoa"


# --- Sub-task B: Cache-Control: no-store on /api/* (auth modes only) ---

def test_oidc_mode_api_response_is_no_store(monkeypatch):
    r = _oidc_client(monkeypatch).get("/api/health")
    assert r.headers.get("cache-control") == "no-store"


# --- Sub-task B (docs): interactive docs disabled in auth mode ---

def test_oidc_mode_docs_are_disabled(monkeypatch):
    c = _oidc_client(monkeypatch)
    assert c.get("/docs").status_code == 404
    assert c.get("/openapi.json").status_code == 404
    assert c.get("/redoc").status_code == 404


# --- The byte-identical invariant: none mode adds NONE of the hardening ---

def test_none_mode_adds_no_security_headers():
    r = _none_client().get("/api/health")
    assert r.status_code == 200
    for name in EXPECTED_HEADERS:
        assert name not in r.headers, f"none-mode leaked hardening header {name!r}"
    assert "content-security-policy" not in r.headers
    # Our middleware didn't run, so we did NOT stamp Server="stoa". (Whatever uvicorn/TestClient
    # emits by default is fine — we just must not have overridden it to our constant.)
    assert r.headers.get("server") != "stoa"


def test_none_mode_api_response_has_no_no_store():
    r = _none_client().get("/api/health")
    # none-mode must not add our Cache-Control; the endpoint sets none of its own either.
    assert r.headers.get("cache-control") != "no-store"


def test_none_mode_docs_still_served():
    c = _none_client()
    assert c.get("/docs").status_code == 200
    assert c.get("/openapi.json").status_code == 200


# --- Sub-task C: CORS cleanup ---

def test_oidc_mode_cors_has_no_dangling_allow_credentials(monkeypatch):
    # A CORS preflight from a cross origin. With an EMPTY allowlist, Starlette's CORSMiddleware must
    # not emit access-control-allow-credentials: true (the dangling-credential misconfig the
    # red-team flagged). Since there's no allowed origin, no ACAC should appear at all.
    c = _oidc_client(monkeypatch)
    r = c.options("/api/health", headers={
        "Origin": "https://evil.example.com",
        "Access-Control-Request-Method": "GET",
    })
    assert r.headers.get("access-control-allow-credentials") != "true"
    # And a plain credentialed request likewise carries no dangling allow-credentials.
    r2 = c.get("/api/health", headers={"Origin": "https://evil.example.com"})
    assert r2.headers.get("access-control-allow-credentials") != "true"


def test_none_mode_cors_credentials_preserved():
    # none-mode uses allow_origins=["*"]; the CORS spec forbids credentials with "*", so
    # allow_credentials was already False. Preserve that exactly — no allow-credentials: true.
    c = _none_client()
    r = c.get("/api/health", headers={"Origin": "https://anything.example.com"})
    assert r.headers.get("access-control-allow-credentials") != "true"
    # The wildcard origin path still works (byte-identical): a wildcard ACAO is emitted.
    assert r.headers.get("access-control-allow-origin") == "*"


# --- Fragile-path lock: headers must be stamped on a STREAMING /api/* response ---

def test_oidc_mode_headers_on_streaming_api_response(monkeypatch):
    """The most fragile case: our middleware sets response.headers BEFORE the body streams. A
    StreamingResponse writes its headers at start-of-body and streams chunks after — so if the
    middleware ever regressed to mutating headers post-body (or if a future BaseHTTPMiddleware swap
    broke streaming header propagation), the security headers would silently vanish on SSE. stoa's
    real streaming endpoint (/ask/stream) needs a brain + DB, so mount a self-contained
    StreamingResponse route under /api/ onto the freshly-built oidc app instead (in tests static_dir
    is unset, so there's no SPA catch-all to shadow it) and assert the full posture survives the stream."""
    from fastapi.responses import StreamingResponse

    app = _oidc_app(monkeypatch)

    async def _smoke_stream():  # noqa: ANN202
        def _chunks():
            yield b"data: one\n\n"
            yield b"data: two\n\n"
        return StreamingResponse(_chunks(), media_type="text/event-stream")

    app.add_api_route("/api/_smoke_stream", _smoke_stream, methods=["GET"])

    with TestClient(app) as c:
        r = c.get("/api/_smoke_stream")
    assert r.status_code == 200
    assert r.text == "data: one\n\ndata: two\n\n"          # the body really streamed
    # Every security header survives the streaming path...
    for name, value in EXPECTED_HEADERS.items():
        assert r.headers.get(name) == value, f"{name} missing/wrong on stream: {r.headers.get(name)!r}"
    assert r.headers.get("content-security-policy") is not None
    assert r.headers.get("server") == "stoa"
    # ...and the /api no-store guard fires on the streamed API response too.
    assert r.headers.get("cache-control") == "no-store"
