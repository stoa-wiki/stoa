"""The OAuth 2.1 AS routes are lifted to the ORIGIN ROOT, DCR registers
PUBLIC clients only, and the AS metadata issuer is exactly the public origin.

These are the security-critical mount properties:
  1. AS metadata (/.well-known/oauth-authorization-server) is served at the root, issuer == the
     public origin, endpoints point at the root, S256-only PKCE.
  2. /authorize + /token resolve at the ROOT, not under the /mcp mount (/mcp/authorize is 404).
  3. When the AS is OFF (auth still on), the AS metadata route is absent (404) but the RS
     discovery doc is intact (200) — the shipped path is byte-identical.
  4. DCR is PUBLIC-only: a confidential-method registration is coerced to token_endpoint_auth_method
     == "none" with NO stored secret (the client-secret bypass fix), and an omitted method also
     ends public.
"""

from urllib.parse import urlsplit

from fastapi.testclient import TestClient

from stoa.api import deps
from stoa.api.app import create_app
from stoa.oauth import store


# --- 1. AS metadata at root, issuer == public origin, S256-only ---
def test_as_metadata_served_at_root(oauth_as_client):
    client, _factory = oauth_as_client
    r = client.get("/.well-known/oauth-authorization-server")
    assert r.status_code == 200, r.text
    b = r.json()
    # issuer MUST equal the public origin exactly (RFC 8414). pydantic AnyHttpUrl normalizes to a
    # trailing slash on a bare origin, so compare origin-normalized (rstrip "/") — the host+scheme
    # is what must match, and it must be EXACTLY the configured public origin.
    assert b["issuer"].rstrip("/") == "https://demo.example.com"
    assert b["authorization_endpoint"] == "https://demo.example.com/authorize"
    assert b["token_endpoint"] == "https://demo.example.com/token"
    assert b.get("registration_endpoint") == "https://demo.example.com/register"
    assert b["code_challenge_methods_supported"] == ["S256"]


# --- 1c. RFC 8414 §3.3: issuer served byte-EXACTLY as the no-slash origin (ChatGPT blocker) ---
def test_as_metadata_issuer_has_no_trailing_slash(oauth_as_client):
    """LIVE-BUG FIX (ChatGPT SILENTLY DISCONNECTS after /token 200): pydantic AnyHttpUrl normalizes a
    host-only origin (AnyHttpUrl('https://host')) to str 'https://host/' WITH a trailing slash, so
    the SDK's model_dump_json serves issuer='https://demo.example.com/'. RFC 8414 §3.1/§3.3 REQUIRE
    the issuer be code-point identical to the origin the well-known doc was fetched from — for a
    host-only issuer that is 'https://<host>' with NO trailing slash (§3.1: any terminating '/' MUST
    be removed). A strict client (ChatGPT) computes expected-issuer = the no-slash origin, sees our
    slash, and per §3.3 'MUST NOT use the metadata' → discards the connection after the token. Claude
    is lenient (works); ChatGPT enforces it. So the served issuer MUST be byte-exactly the no-slash
    origin — NOT merely equal after rstrip('/')."""
    client, _factory = oauth_as_client
    r = client.get("/.well-known/oauth-authorization-server")
    assert r.status_code == 200, r.text
    b = r.json()
    # Byte-exact, NOT rstrip-normalized: the served value itself must carry no trailing slash.
    assert b["issuer"] == "https://demo.example.com", b["issuer"]
    assert not b["issuer"].endswith("/"), b["issuer"]


# --- 1d. RFC 8414 conformance: issuer is host-only (scheme://host[:port], no path/query/fragment) ---
def test_as_metadata_issuer_is_host_only_no_path(oauth_as_client):
    """RFC 8414 §2: the issuer is scheme://host[:port] with no query/fragment and, for a host-only
    origin, no path component at all (the sole terminating '/' is removed). Assert the served issuer
    parses to an empty path with no query/fragment."""
    client, _factory = oauth_as_client
    r = client.get("/.well-known/oauth-authorization-server")
    assert r.status_code == 200, r.text
    parts = urlsplit(r.json()["issuer"])
    assert parts.scheme == "https"
    assert parts.netloc == "demo.example.com"
    assert parts.path == "", parts.path       # host-only: no path, no trailing slash
    assert parts.query == ""
    assert parts.fragment == ""


# --- 1e. RS ↔ AS cross-match: RS authorization_servers[0] == AS issuer, both no-slash ---
def test_rs_authorization_servers_no_slash_and_matches_as_issuer(oauth_as_client):
    """A strict client cross-checks that the RS protected-resource metadata's authorization_servers
    entry matches the AS issuer EXACTLY (code-point). Both are built from the same slashed AnyHttpUrl,
    so both must be stripped to the no-slash host-only origin AND be byte-identical. FAIL-FIRST: the
    RS doc currently serves 'https://demo.example.com/' (slash) while (post-fix) the AS issuer is
    slashless — a mismatch a strict client rejects."""
    client, _factory = oauth_as_client
    as_doc = client.get("/.well-known/oauth-authorization-server")
    assert as_doc.status_code == 200, as_doc.text
    as_issuer = as_doc.json()["issuer"]

    rs = client.get("/.well-known/oauth-protected-resource/mcp")
    assert rs.status_code == 200, rs.text
    authz_servers = rs.json()["authorization_servers"]
    assert authz_servers == ["https://demo.example.com"], authz_servers
    assert not authz_servers[0].endswith("/"), authz_servers[0]
    # The cross-match a strict client enforces: byte-exactly equal.
    assert authz_servers[0] == as_issuer, (authz_servers[0], as_issuer)
    # resource keeps its real path /mcp untouched (no trailing-slash issue there).
    assert rs.json()["resource"] == "https://demo.example.com/mcp"


# --- 1f. Regression: stripping the issuer slash left every OTHER AS field byte-unchanged/correct ---
def test_as_metadata_other_fields_unchanged_after_issuer_strip(oauth_as_client):
    """The endpoints are derived from the issuer separately (build_metadata rstrips the issuer before
    appending /authorize etc.), so they already carry no double-slash — stripping the SERVED issuer's
    trailing slash must NOT alter them. Assert the full field set is exactly right."""
    client, _factory = oauth_as_client
    b = client.get("/.well-known/oauth-authorization-server").json()
    assert b["authorization_endpoint"] == "https://demo.example.com/authorize"
    assert b["token_endpoint"] == "https://demo.example.com/token"
    assert b["registration_endpoint"] == "https://demo.example.com/register"
    assert b["revocation_endpoint"] == "https://demo.example.com/revoke"
    assert b["token_endpoint_auth_methods_supported"] == ["none"]
    assert b["revocation_endpoint_auth_methods_supported"] == ["none"]
    assert b["code_challenge_methods_supported"] == ["S256"]
    assert b["scopes_supported"] == ["read", "write"]
    assert b["grant_types_supported"] == ["authorization_code", "refresh_token"]
    assert b["response_types_supported"] == ["code"]


# --- 1b. AS metadata advertises token_endpoint auth method "none" (public-only AS) ---
def test_as_metadata_advertises_none_auth_method(oauth_as_client):
    """LIVE-BUG FIX (ChatGPT can't connect): stoa's DCR issues PUBLIC clients only
    (token_endpoint_auth_method="none" + PKCE), but the SDK's build_metadata HARDCODES
    token_endpoint_auth_methods_supported=["client_secret_post","client_secret_basic"] and never
    "none". A strict public client (ChatGPT) reads this metadata to confirm it can authenticate at
    /token WITHOUT a secret; with "none" absent it treats the AS as incompatible and abandons the
    connection AFTER /token 200 (zero /mcp calls). Claude.ai is lenient and tolerates the omission.
    RFC 8414 says the field lists the methods the token endpoint supports — for a public-only AS
    that MUST include "none". This serves the doc over the wire and asserts "none" is advertised for
    BOTH the token endpoint and (for consistency, our /revoke is public too) the revocation endpoint."""
    client, _factory = oauth_as_client
    r = client.get("/.well-known/oauth-authorization-server")
    assert r.status_code == 200, r.text
    b = r.json()
    assert "none" in (b.get("token_endpoint_auth_methods_supported") or []), b
    # /revoke is public too — advertise "none" there as well so the doc is internally consistent.
    assert "none" in (b.get("revocation_endpoint_auth_methods_supported") or []), b


# --- 2. /authorize + /token at root; NOT under the /mcp mount ---
def test_as_endpoints_resolve_at_root_not_under_mount(oauth_as_client):
    client, _factory = oauth_as_client
    # A bare GET /authorize reaches the SDK handler (400 for a malformed request), NOT the SPA 404.
    assert client.get("/authorize").status_code != 404
    # A bare POST /token reaches the token handler (401 client-auth), NOT 404.
    assert client.post("/token", data={}).status_code != 404
    # The SDK bakes these into the /mcp sub-app when auth_server_provider is set; we STRIP them, so
    # /mcp/authorize must 404 (routes live only at the root the metadata advertises).
    assert client.post("/mcp/authorize", json={}).status_code == 404
    assert client.get("/mcp/.well-known/oauth-authorization-server").status_code == 404


# --- 3. AS off (auth on): no AS metadata, RS discovery intact ---
def test_as_metadata_absent_when_disabled_but_rs_intact(pg_url, monkeypatch):
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker, Session
    from stoa.models import Base

    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    # auth ON (oidc) but AS OFF — the shipped RS-only path.
    for _k, _v in dict(auth_mode="oidc", auth_session_secret="x" * 32,
                       auth_oidc_issuer="https://issuer.example.com",
                       auth_oidc_client_id="testclient",  # boot guard B: legacy path needs a client id too
                       auth_public_origin="https://demo.example.com",
                       oauth_as_enabled=False).items():
        monkeypatch.setattr(deps._settings, _k, _v, raising=False)
    monkeypatch.setattr("stoa.api.deps._session_factory", factory)
    app = create_app()
    c = TestClient(app)
    # No AS metadata (nothing to advertise — the AS isn't running).
    assert c.get("/.well-known/oauth-authorization-server").status_code == 404
    # /authorize / /token are NOT registered → 404 (not masked as the SPA shell).
    assert c.get("/authorize").status_code == 404
    assert c.post("/token", data={}).status_code == 404
    # But the RFC 9728 RS discovery doc IS still served (the RS path intact).
    r = c.get("/.well-known/oauth-protected-resource/mcp")
    assert r.status_code == 200
    assert r.json()["resource"].rstrip("/").endswith("/mcp")
    engine.dispose()


# --- 4. DCR PUBLIC-only (requirement D: the client-secret bypass fix) ---
def test_dcr_coerces_confidential_to_public(oauth_as_client):
    client, factory = oauth_as_client
    r = client.post("/register", json={
        "redirect_uris": ["https://c.example/cb"],
        "token_endpoint_auth_method": "client_secret_post",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"]})
    assert r.status_code == 201, r.text
    body = r.json()
    # Honest 201: coerced to public, and NO phantom secret the client can't use.
    assert body["token_endpoint_auth_method"] == "none"
    assert "client_secret" not in body
    # The STORED client is public with no secret hash — so /token takes ClientAuthenticator's
    # "none" branch (PKCE is the protection), never the unverifiable-secret branch.
    s = factory()
    try:
        row = store.load_client(s, body["client_id"])
        assert row is not None
        assert row.token_endpoint_auth_method == "none"
        assert row.client_secret_hash is None
    finally:
        s.close()


def test_dcr_omitted_method_also_public(oauth_as_client):
    client, factory = oauth_as_client
    # Omit token_endpoint_auth_method entirely — the SDK would default it to client_secret_post and
    # mint a secret; our coercion forces public before the SDK sees it.
    r = client.post("/register", json={
        "redirect_uris": ["https://c2.example/cb"],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"]})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["token_endpoint_auth_method"] == "none"
    assert "client_secret" not in body
    s = factory()
    try:
        row = store.load_client(s, body["client_id"])
        assert row is not None and row.token_endpoint_auth_method == "none"
        assert row.client_secret_hash is None
    finally:
        s.close()
