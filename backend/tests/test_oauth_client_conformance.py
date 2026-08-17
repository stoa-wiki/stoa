"""THE real-MCP-client OAuth conformance catalog for stoa's OAuth 2.1 AS.

This is the ONE authoritative, discoverable place that catalogs everything a REAL MCP client requires
of stoa's Authorization Server to connect — Claude.ai, ChatGPT, Cursor, Claude Code, and Amazon Quick.
The invariants here were distilled from LIVE ACCEPTANCE on 2026-07-12, where five real-client-
compatibility bugs surfaced that our (green) tests had missed — each because the tests exercised a
CONVENIENT shape rather than the exact shape a real client sends over the wire.

Read this file to answer: "what must hold for real clients to connect to stoa's OAuth AS?" and "when
I add a new client, where do I record its shape?" The deep per-area tests remain the detailed proofs;
this file is the single-screen contract that points at them.

────────────────────────────────────────────────────────────────────────────────────────────────────
THE FIVE BUG CLASSES FOUND IN ACCEPTANCE (and the invariant each locks in):

  1. ISSUER TRAILING-SLASH MISMATCH (RFC 8414 §3.1/§3.3) — ChatGPT SILENTLY DISCONNECTS after a /token
     200. pydantic AnyHttpUrl normalizes a host-only origin to "https://host/" (with a slash); a strict
     client computes expected-issuer as the no-slash origin, sees our slash, and per §3.3 discards the
     connection. Locked by: the served issuer is host-only with NO trailing slash + no path/query/
     fragment (test 1), AND the RS `authorization_servers[0]` cross-matches the AS issuer byte-exactly
     (test 2).

  2. token_endpoint auth method "none" NOT ADVERTISED — ChatGPT (a strict PUBLIC client) reads the AS
     metadata to confirm it can authenticate at /token WITHOUT a secret; with "none" absent from
     token_endpoint_auth_methods_supported it treats the AS as incompatible and abandons after /token
     200 (zero /mcp calls). Locked by: the metadata advertises "none" (test 3).

  3. NO-SCOPE DCR REGISTRATION → invalid_scope AT /authorize — ChatGPT/Claude.ai OMIT the `scope` field
     at DCR; the empty stored scope made the SDK's validate_scope allow-list empty, so /authorize 302'd
     with error=invalid_scope instead of reaching consent. Locked by: a no-scope registration may still
     REQUEST read+write and reaches consent, never invalid_scope (test 5).

  4. /authorize OMITTING scope → EMPTY (read-only) TOKEN — Claude.ai's /authorize sends NO `scope`
     param; the pre-fix broker turned that into an empty grant → a read-only token → Claude's ingest
     failed ("your Stoa token is read-only"). Locked by: an /authorize that omits scope DEFAULTS to the
     client's registered scope (test 6).

  5. BARE /mcp (NO TRAILING SLASH) SHADOWED BY THE SPA CATCH-ALL → 405 — every client POSTs the
     advertised no-slash `/mcp`, but on a built-SPA deploy the GET-only SPA catch-all shadowed the
     mount's slash-redirect, so a real client's POST /mcp got 405 (can't connect) even though OAuth
     fully worked. Locked by: POST /mcp (no slash) reaches the auth-wrapped transport (401, NOT
     405/404/SPA) under a built-SPA deploy (test 7).

The same acceptance cycle also restored the HEADER-ONLY PAT path (Amazon Quick + Claude Code connect
with a Personal Access Token, not OAuth): when the AS turned ON, the AS-active RS verifier must accept
a PAT ("stoa_pat_…", a long-lived token the owner mints by hand) OR an audience-bound oauth_access
token — locked by test 8. Tests 4 (PKCE S256 advertised — a standing OAuth 2.1 requirement) and 9 (the
full register→consent→token→/mcp loop for a real-client shape) round out the connect contract.

────────────────────────────────────────────────────────────────────────────────────────────────────
**THE RULE — when you add support for a new MCP client, add its registration/connection SHAPE to the
REAL_CLIENT_SHAPES / cases here (and, for the full loop, to test_oauth_dcr_e2e's REAL_CLIENT_SHAPES).
A convenient-shape-only test is structurally blind to the exact class of bug that reached production.
Your manual test should only ever CONFIRM what this gate proves, never DISCOVER a gap.**
────────────────────────────────────────────────────────────────────────────────────────────────────

DEEPER PER-AREA PROOFS (this file is a CATALOG, not a duplication — the exhaustive proofs live in):
  • tests/test_oauth_dcr_e2e.py         — the full authorization-code state machine across all
                                          real-client registration shapes (the heavy end-to-end loops).
  • tests/test_oauth_provider.py        — StoaOAuthProvider scope defaulting, PKCE, token/refresh,
                                          load_access_token allowlist (oauth_access + PAT, kinds).
  • tests/test_oauth_mount.py           — AS metadata at the origin root, issuer no-slash, RS↔AS
                                          cross-match, DCR public-only coercion, AS-off RS-intact.
  • tests/test_mcp_auth.py              — the MCP auth adapter: PAT vs oauth_access, audience binding,
                                          refresh-as-bearer rejection, PAT confinement (scope/brain).
  • tests/test_mcp_noslash_routing.py   — the bare-/mcp routing fix (SPA-catch-all deploy simulation),
                                          both transports auth-gated, audience-bound token on both paths.
  • tests/test_mcp_authz_matrix.py      — cross-tenant/IDOR authz on the tool surface (authorize_brain).

WHEN TO RE-RUN: any change to the OAuth AS (provider/store/tokens/consent/metadata), the AS mount, the
/mcp routing, or the MCP auth adapter. Runs in the default suite (in-process, fake LLM; needs a test
Postgres — self-skips if none is reachable).
"""

from __future__ import annotations

from urllib.parse import urlsplit

# ── REUSE, don't reinvent ────────────────────────────────────────────────────────────────────────
# The full-loop machinery + real-client SHAPE constants are the authoritative helpers in
# test_oauth_dcr_e2e; the built-SPA deploy simulation is the authoritative helper in
# test_mcp_noslash_routing. We import them so this catalog stays a thin, non-duplicative pointer.
from tests.test_oauth_dcr_e2e import (
    LEAN5,
    REDIRECT_URI,
    _authorize_to_consent,
    _mcp_tools_list,
    _pkce,
    _register_public_client,
    _run_full_loop,
)
from tests.test_mcp_noslash_routing import (
    INIT,
    JSON_SSE,
    _lifespan_client,
    _make_as_app,
)

PUBLIC_ORIGIN = "https://demo.example.com"  # what the oauth_as_client fixture configures


# ══════════════════════════════════════════════════════════════════════════════════════════════════
# BUG CLASS 1 — RFC 8414 issuer must be host-only, no trailing slash, and cross-match the RS.
# ══════════════════════════════════════════════════════════════════════════════════════════════════

def test_issuer_is_host_only_no_trailing_slash(oauth_as_client):
    """ChatGPT (strict RFC 8414 client): a trailing slash on the served issuer → it discards the
    connection AFTER /token 200 (§3.3). The issuer MUST be scheme://host[:port], byte-exactly the
    origin, with NO trailing slash and no path/query/fragment."""
    client, _factory = oauth_as_client
    r = client.get("/.well-known/oauth-authorization-server")
    assert r.status_code == 200, r.text
    issuer = r.json()["issuer"]
    parts = urlsplit(issuer)
    assert issuer == PUBLIC_ORIGIN, (
        f"ChatGPT breaks: served issuer {issuer!r} != the no-slash origin {PUBLIC_ORIGIN!r}")
    assert not issuer.endswith("/"), f"ChatGPT breaks: issuer has a trailing slash: {issuer!r}"
    assert parts.path == "", f"ChatGPT breaks: issuer carries a path {parts.path!r}"
    assert parts.query == "" and parts.fragment == "", (
        f"ChatGPT breaks: issuer carries query/fragment: {issuer!r}")


def test_rs_authorization_servers_cross_match_as_issuer(oauth_as_client):
    """Strict clients cross-check the RS protected-resource metadata's authorization_servers[0]
    against the AS issuer; any mismatch (e.g. one carrying a slash, the other not) breaks them. Both
    must be byte-identical and slashless."""
    client, _factory = oauth_as_client
    as_doc = client.get("/.well-known/oauth-authorization-server")
    rs_doc = client.get("/.well-known/oauth-protected-resource/mcp")
    assert as_doc.status_code == 200 and rs_doc.status_code == 200, (as_doc.text, rs_doc.text)
    as_issuer = as_doc.json()["issuer"]
    authz_servers = rs_doc.json()["authorization_servers"]
    assert authz_servers[0] == as_issuer, (
        f"strict client breaks: RS authorization_servers[0]={authz_servers[0]!r} != "
        f"AS issuer={as_issuer!r}")
    assert not authz_servers[0].endswith("/"), (
        f"strict client breaks: RS authorization_servers[0] has a trailing slash: {authz_servers[0]!r}")


# ══════════════════════════════════════════════════════════════════════════════════════════════════
# BUG CLASS 2 — the AS must advertise token_endpoint_auth_method "none" (public-only AS).
# ══════════════════════════════════════════════════════════════════════════════════════════════════

def test_metadata_advertises_token_endpoint_auth_none(oauth_as_client):
    """ChatGPT (strict PUBLIC client): with "none" absent from token_endpoint_auth_methods_supported
    it can't confirm secret-less auth at /token and abandons the connection after /token 200. The
    public-only AS MUST advertise "none"."""
    client, _factory = oauth_as_client
    r = client.get("/.well-known/oauth-authorization-server")
    assert r.status_code == 200, r.text
    methods = r.json().get("token_endpoint_auth_methods_supported") or []
    assert "none" in methods, (
        f"ChatGPT breaks: token_endpoint_auth_methods_supported={methods} does not advertise 'none' "
        f"(a strict public client can't confirm secret-less /token auth)")


# ══════════════════════════════════════════════════════════════════════════════════════════════════
# STANDING OAUTH 2.1 REQUIREMENT — PKCE S256 must be advertised (all clients).
# ══════════════════════════════════════════════════════════════════════════════════════════════════

def test_metadata_advertises_pkce_s256(oauth_as_client):
    """All MCP clients (OAuth 2.1 mandates PKCE): the AS must advertise S256 as its code-challenge
    method, and ONLY S256 (never the insecure 'plain')."""
    client, _factory = oauth_as_client
    r = client.get("/.well-known/oauth-authorization-server")
    assert r.status_code == 200, r.text
    methods = r.json().get("code_challenge_methods_supported")
    assert methods == ["S256"], (
        f"clients break: code_challenge_methods_supported={methods} != ['S256'] (OAuth 2.1 PKCE)")


# ══════════════════════════════════════════════════════════════════════════════════════════════════
# BUG CLASS 3 — a no-scope DCR registration must still be allowed to REQUEST read+write.
# ══════════════════════════════════════════════════════════════════════════════════════════════════

def test_no_scope_registration_may_request_read_write(oauth_as_client):
    """ChatGPT/Claude.ai OMIT the `scope` field at DCR. Pre-fix the empty stored scope made the SDK's
    validate_scope allow-list empty, so /authorize?scope=read+write 302'd error=invalid_scope instead
    of reaching consent. The fix defaults an absent scope to the AS's full supported set, so the client
    may request up to read+write. Proven end-to-end: register with NO scope, then /authorize requesting
    'read write' reaches the consent screen — never error=invalid_scope."""
    client, factory = oauth_as_client
    from stoa.oauth import store
    _verifier, challenge = _pkce()
    client_id = _register_public_client(client, scope=None)  # scope field OMITTED (the live shape)

    # The stored client may request the full supported set (not an empty allow-list).
    s = factory()
    try:
        row = store.load_client(s, client_id)
        assert row is not None and row.scope == "read write", (
            f"ChatGPT/Claude.ai break: no-scope DCR stored scope={row.scope if row else None!r} "
            f"(empty → invalid_scope at /authorize)")
    finally:
        s.close()

    # And the real /authorize?scope=read+write reaches consent, not error=invalid_scope.
    rid = _authorize_to_consent(client, client_id, challenge, scope="read write")
    assert rid, "ChatGPT/Claude.ai break: no-scope client's /authorize did not reach consent"


# ══════════════════════════════════════════════════════════════════════════════════════════════════
# BUG CLASS 4 — an /authorize that OMITS scope must default to the client's registered scope.
# ══════════════════════════════════════════════════════════════════════════════════════════════════

def test_authorize_omitting_scope_defaults_to_registered(oauth_as_client):
    """Claude.ai's /authorize sends NO `scope` param. Pre-fix that became an empty grant → a read-only
    token → Claude's ingest failed ("your Stoa token is read-only"). The fix defaults an absent request
    scope to the client's REGISTERED scope. Register 'read write', hit /authorize WITHOUT scope, and
    assert the stashed pending grant carries 'read write' (a write-capable token), not empty."""
    client, _factory = oauth_as_client
    _verifier, challenge = _pkce()
    client_id = _register_public_client(client, scope="read write")
    # scope=None OMITS the `scope` param entirely (the Claude.ai shape) → must reach consent.
    rid = _authorize_to_consent(client, client_id, challenge, scope=None)
    pending = client.app.state.oauth_provider.stash.get(rid)
    assert pending is not None and pending.scope == "read write", (
        f"Claude.ai breaks: /authorize omitting scope stashed scope="
        f"{pending.scope if pending else None!r} (empty → read-only token → ingest blocked)")


# ══════════════════════════════════════════════════════════════════════════════════════════════════
# BUG CLASS 5 — the bare /mcp (no trailing slash) must reach the transport under a built-SPA deploy.
# ══════════════════════════════════════════════════════════════════════════════════════════════════

def test_bare_mcp_no_slash_reaches_transport_under_built_spa(pg_url, monkeypatch, tmp_path):
    """ALL clients POST the advertised no-slash `/mcp`. On a built-SPA deploy (static_dir set) the
    GET-only SPA catch-all shadowed the mount's slash-redirect, so a real client's POST /mcp got 405
    and could not connect — even though OAuth fully worked. Post-fix POST /mcp (no slash) reaches the
    auth-wrapped transport → 401 (auth-gated), exactly like /mcp/ — NOT a 405/404/SPA shell.
    follow_redirects=False so a sneaky 307 is caught, not silently followed."""
    (tmp_path / "index.html").write_text("<html><body>SPA SHELL</body></html>")
    app, _factory, engine = _make_as_app(pg_url, monkeypatch, str(tmp_path))
    try:
        with _lifespan_client(app) as c:
            r = c.post("/mcp", headers=JSON_SSE, json=INIT, follow_redirects=False)
        assert r.status_code == 401, (
            f"real clients break: POST /mcp (no slash) should reach the auth-wrapped transport (401), "
            f"got {r.status_code} (allow={r.headers.get('allow')}) — the SPA catch-all shadowed the "
            f"mount: {r.text[:160]}")
        assert "SPA SHELL" not in r.text, "real clients break: bare /mcp was masked as the SPA shell"
    finally:
        engine.dispose()


# ══════════════════════════════════════════════════════════════════════════════════════════════════
# HEADER-ONLY PAT PATH — the AS-active RS verifier must accept a PAT bearer (Amazon Quick, Claude Code).
# ══════════════════════════════════════════════════════════════════════════════════════════════════

def test_pat_bearer_authenticates_mcp_when_as_on(oauth_as_client):
    """Amazon Quick + Claude Code connect header-only with a PAT ("stoa_pat_…", a long-lived token the
    owner mints by hand), not OAuth. When the AS turned ON, the AS-active RS verifier
    (provider.load_access_token) must accept a PAT OR an audience-bound oauth_access token — pre-fix it
    accepted only oauth_access, so every header-only client was 401'd at /mcp. Proven end-to-end: mint
    a real PAT, present it as the /mcp bearer, and reach the lean-5 tool surface."""
    from stoa.auth.tokens import mint_token
    from stoa.models import Identity as IdentityRow
    client, factory = oauth_as_client

    s = factory()
    try:
        me = IdentityRow(subject="oidc|quick", email="quick@x.io", is_owner=True)
        s.add(me)
        s.flush()
        raw, _row = mint_token(s, me.id, name="quick", scope="read write")
        s.commit()
    finally:
        s.close()

    with client:  # context-manager runs the app lifespan (the MCP session manager /mcp needs)
        result = _mcp_tools_list(client, raw)
    names = {t["name"] for t in result["result"]["tools"]}
    assert names == LEAN5, (
        f"Amazon Quick / Claude Code break: a PAT bearer at /mcp (AS on) did not reach the lean-5 "
        f"surface — got {sorted(names)}")


# ══════════════════════════════════════════════════════════════════════════════════════════════════
# THE END-TO-END CATALOG ENTRY — one representative real-client full loop.
# ══════════════════════════════════════════════════════════════════════════════════════════════════

def test_full_oauth_loop_no_scope_representative(oauth_as_client):
    """One representative end-to-end proof that a real-client SHAPE connects all the way through:
    register (NO scope — the ChatGPT/Claude.ai default that shipped the invalid_scope bug) → login →
    /authorize → consent APPROVE → /token (PKCE-verified) → access+refresh (granted 'read write') →
    authenticated /mcp tools/list == the lean-5 surface. This is a deliberately LIGHT catalog entry:
    the FULL matrix of real-client shapes (explicit / no_scope / https-non-loopback redirect) is the
    heavy parametrized proof in tests/test_oauth_dcr_e2e.py::test_dcr_full_loop_real_client_shapes —
    when you onboard a new client, add its shape THERE too."""
    client, factory = oauth_as_client
    _run_full_loop(client, factory, register_scope=None, redirect_uri=REDIRECT_URI,
                   subject="oidc|conformance", email="conformance@x.io")
