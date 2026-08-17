"""The AUTHORITATIVE full-loop OAuth 2.1 AS proof (in-process, deterministic).

WHAT THIS PROVES (end-to-end, the whole authorization-code state machine a real DCR client walks):

    DCR /register  →  /authorize (broker → consent redirect)  →  in-app consent APPROVE
      →  authorization code  →  /token (PKCE-verified exchange)  →  access_token + refresh_token
      →  authenticated /mcp initialize + tools/list == the lean-5 surface.

MAINTENANCE INVARIANT (a no-scope invalid_scope bug once reached production):
this gate MUST exercise the shapes REAL MCP clients send BY DEFAULT — a registration with NO `scope`
field (ChatGPT/Claude.ai omit it) and a non-loopback https `redirect_uri` — NOT just an explicit
`scope` + a loopback redirect. A convenient-shape-only test is structurally blind to the exact class
of bug that shipped (a no-scope client 302'd from /authorize with error=invalid_scope). When you add a
new client, ADD ITS REGISTRATION SHAPE to the parametrized cases in test_dcr_full_loop_real_client_shapes.

It is the counterpart to scripts/smoke/oauth_dcr_smoke.sh: the bash smoke drives the REAL HTTP wire
(real transport, real headers, the logged-OUT guards) but CANNOT complete the consent-approve leg
headlessly (that leg needs a logged-in browser session + an OIDC login the shell can't reproduce).
This test drives the FULL happy path IN-PROCESS via TestClient, which CAN mint a server-side session
the same way tests/test_oauth_consent_flow.py does — so the approve→code→token→/mcp state machine is
proven here, deterministically, with the `fake` LLM (transport/shape, not answer quality).

HOW THE LOGGED-IN SESSION IS OBTAINED (TEST-SIDE ONLY — no production backdoor):
    We create a server-side session directly through the SAME app.state.session_store the running
    server uses (store.create(...)), then set its __Host- cookie on the TestClient — byte-identical
    to tests/test_oauth_consent_flow.py::_login. This is the SAME seam a real OIDC callback uses to
    mint a session; the test simply skips the IdP round-trip. NOTHING here adds a prod code path that
    bypasses login — current_identity still resolves the real cookie, and the consent POST still
    passes through the real csrf_protect guard (we send the real synchronizer token).

WHY THE /mcp BEARER IS THE oauth_access TOKEN (not a hand-minted PAT): on the AS-active path the
SDK's RS token verifier is provider.load_access_token, which accepts ONLY kind=="oauth_access"
tokens whose RFC 8707 audience (oauth_resource) matches this RS. So the ONLY credential that opens
/mcp here is one minted by the very /token exchange under test — which is exactly the property we
want to prove (the token this AS issues actually authenticates at its own resource server).

WHEN TO RE-RUN (touch-what-it-tests): any change to the OAuth AS provider/store/tokens/consent
routes, the AS mount, the /token or /authorize handlers wiring, or the MCP auth adapter. Runs in the
default suite (in-process, fake LLM, needs only a test Postgres — self-skips if none is reachable).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from urllib.parse import parse_qs, urlsplit

import pytest

from stoa.auth.session import COOKIE_NAME
from stoa.oauth import store

# TestClient's default origin. A same-origin consent POST uses this Origin; it is an allowed origin
# for csrf_protect (mirrors tests/test_oauth_consent_flow.py::SAME_ORIGIN).
SAME_ORIGIN = "http://testserver"
# The oauth_as_client fixture configures this public origin; the RS resource is <origin>/mcp, and the
# token's RFC 8707 audience must equal it or provider.load_access_token rejects the /mcp bearer.
PUBLIC_ORIGIN = "https://demo.example.com"
RESOURCE = f"{PUBLIC_ORIGIN}/mcp"
REDIRECT_URI = "http://localhost:8080/callback"  # loopback http is an allowed DCR redirect (RFC 8252)
# A Host the MCP transport-security localhost-only default (mcp_allowed_hosts unset) accepts, so the
# in-process /mcp POST isn't 421'd on TestClient's default "testserver" Host. Any "localhost:<port>".
MCP_HOST = "localhost:8080"


def _pkce() -> tuple[str, str]:
    """A spec-valid PKCE pair: a 43-char base64url code_verifier + its S256 code_challenge. The
    bash smoke demonstrates the identical transform with openssl; the SDK's /token recomputes and
    compares this challenge, so a wrong pair would fail the exchange with invalid_grant."""
    verifier = base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


def _seed_owner(factory, subject: str = "oidc|dcr", email: str = "dcr@x.io"):
    """Persist the resource-owner identity current_identity resolves from the seeded cookie."""
    from stoa.models import Identity as IdentityRow
    s = factory()
    try:
        row = IdentityRow(subject=subject, email=email, is_owner=True)
        s.add(row)
        s.commit()
        return row.id, subject, email
    finally:
        s.close()


def _login(client, subject: str, email: str) -> tuple[str, str]:
    """Mint a real server-side session (the SAME store the server uses) + set its cookie; return
    (sid, csrf). Mirrors tests/test_oauth_consent_flow.py::_login — test-side session seeding only."""
    store_ = client.app.state.session_store
    sid = store_.create(subject=subject, email=email, display_name=email)
    client.cookies.set(COOKIE_NAME, sid)
    return sid, store_.csrf_for(sid)


def _register_public_client(client, scope: str | None = "read write",
                            redirect_uri: str = REDIRECT_URI) -> str:
    """DCR /register a public client over the real route; assert the public-only invariant; return
    the issued client_id. Pass scope=None to OMIT the scope field entirely — the way a real client
    (ChatGPT/Claude.ai) registers when it doesn't send a scope — which is the LIVE-BUG path.
    redirect_uri defaults to the loopback callback but a real client registers a NON-loopback https
    callback (ChatGPT: https://chatgpt.com/connector/oauth/<id>) — pass it to prove that shape."""
    body = {
        "redirect_uris": [redirect_uri],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
        "client_name": "dcr-e2e",
    }
    if scope is not None:
        body["scope"] = scope
    r = client.post("/register", json=body)
    assert r.status_code == 201, r.text
    body = r.json()
    # PUBLIC-only invariant: no secret is minted, method stays "none".
    assert body["token_endpoint_auth_method"] == "none", body
    assert "client_secret" not in body, body
    assert body.get("client_id"), body
    return body["client_id"]


def _authorize_to_consent(client, client_id: str, challenge: str, *, scope: str | None = "read write",
                          state: str = "xyz", redirect_uri: str = REDIRECT_URI) -> str:
    """Drive the REAL /authorize broker with NO follow — assert it 302s to the in-app consent URL
    (NOT an error=invalid_scope redirect back to the client) and return the pending-request id (rid).
    This exercises the actual broker (provider.authorize stashes the request), not a direct stash.put.

    scope=None OMITS the `scope` param entirely — the Claude.ai shape: Claude's /authorize sends NO
    scope at all (ChatGPT sends "read write"). The SDK then calls validate_scope(None)→None, so
    params.scopes is None, and the broker must DEFAULT to the client's registered scope (not empty)."""
    params = {
        "response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
        "resource": RESOURCE,
    }
    if scope is not None:
        params["scope"] = scope
    r = client.get("/authorize", params=params, follow_redirects=False)
    assert r.status_code == 302, r.text
    location = r.headers["location"]
    assert "error=invalid_scope" not in location, f"authorize rejected scope: {location}"
    assert "/oauth/consent/" in location, location
    return location.rstrip("/").rsplit("/", 1)[-1]


def _mcp_tools_list(client, access_token: str):
    """Open a real /mcp Streamable-HTTP session with the oauth_access bearer (initialize →
    initialized notification → tools/list) and return the parsed tools/list JSON-RPC result."""
    base = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Host": MCP_HOST,
    }
    init = client.post("/mcp/", headers=base, json={
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                   "clientInfo": {"name": "dcr-e2e", "version": "1"}}})
    assert init.status_code == 200, f"/mcp initialize failed: {init.status_code} {init.text}"
    sid = init.headers.get("mcp-session-id")
    assert sid, f"no mcp-session-id on initialize response: {dict(init.headers)}"
    authed = {**base, "mcp-session-id": sid}
    # The initialized notification (no id) → 202 Accepted; required before tools/list is served.
    client.post("/mcp/", headers=authed,
                json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    tl = client.post("/mcp/", headers=authed,
                     json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert tl.status_code == 200, f"/mcp tools/list failed: {tl.status_code} {tl.text}"
    return tl.json()


LEAN5 = {"stoa_ask", "stoa_list_brains", "stoa_lookup_entity",
         "stoa_ingest_document", "stoa_ingest_status"}


def _run_full_loop(client, factory, *, register_scope: str | None, redirect_uri: str,
                   subject: str, email: str, authorize_scope: str | None = "read write",
                   expected_granted: str = "read write"):
    """The authoritative full-loop assertion path, shared across real-client registration shapes so
    the SAME state machine is proven for every shape (not near-duplicate copies). Drives:
      DCR /register (public-only invariant) → login → /authorize (→ CONSENT, never
      error=invalid_scope) → consent APPROVE → code on the client's OWN registered callback → /token
      (PKCE-verified) → access_token + refresh_token (granted scope == expected_granted) → /mcp tools/list.

    `register_scope` is what the client sends at DCR (None ⇒ the scope field is OMITTED, the real
    ChatGPT/Claude.ai default); `redirect_uri` is the callback it registers (loopback http or a
    non-loopback https hosted-connector callback). `authorize_scope` is what /authorize REQUESTS
    (None ⇒ the scope param is OMITTED — the Claude.ai shape, where the broker must DEFAULT to the
    client's registered scope). `expected_granted` is the scope the consent + minted token must carry."""
    owner_id = _seed_owner(factory, subject=subject, email=email)[0]
    verifier, challenge = _pkce()

    with client:  # context-manager → runs the app lifespan (the MCP session manager /mcp needs)
        client_id = _register_public_client(client, scope=register_scope, redirect_uri=redirect_uri)
        _login(client, subject, email)
        rid = _authorize_to_consent(client, client_id, challenge, scope=authorize_scope,
                                    redirect_uri=redirect_uri)

        # The logged-in owner sees what the client asked for (login-gated consent details).
        details = client.get(f"/api/oauth/consent/{rid}")
        assert details.status_code == 200, details.text
        assert details.json()["scope"] == expected_granted

        # APPROVE (real csrf_protect fires — we send the real synchronizer token) → mints the code.
        sid_csrf = client.app.state.session_store.csrf_for(
            client.cookies.get(COOKIE_NAME))
        approve = client.post(f"/api/oauth/consent/{rid}", json={"approve": True},
                              headers={"Origin": SAME_ORIGIN, "X-CSRF-Token": sid_csrf})
        assert approve.status_code == 200, approve.text
        redirect_to = approve.json()["redirect_to"]
        # construct_redirect_uri built the CLIENT's OWN registered callback (loopback OR non-loopback
        # https), carrying the code + echoed state — the production redirect shape.
        assert redirect_to.startswith(redirect_uri), redirect_to
        qs = parse_qs(urlsplit(redirect_to).query)
        assert qs.get("state") == ["xyz"], redirect_to
        code = qs["code"][0]

        # The consent was persisted for this owner (the grant is durable, not just the code).
        s = factory()
        try:
            assert [c.client_id for c in store.list_consents(s, owner_id=owner_id)] == [client_id]
        finally:
            s.close()

        # /token: PKCE-verified authorization_code exchange → the token PAIR. redirect_uri MUST match
        # the one bound to the code at /authorize (the SDK re-checks it), so we pass the same one.
        tok = client.post("/token", data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
            "client_id": client_id, "code_verifier": verifier})
        assert tok.status_code == 200, tok.text
        payload = tok.json()
        assert payload["token_type"] == "Bearer", payload
        assert isinstance(payload.get("access_token"), str) and payload["access_token"], payload
        assert isinstance(payload.get("refresh_token"), str) and payload["refresh_token"], payload
        # Granted scope matches expected_granted even when the client OMITTED scope at DCR (the fix:
        # default_scopes fills it) or OMITTED scope at /authorize (the fix: the broker defaults to the
        # client's registered scope) — the exact properties the no-scope live bugs violated.
        assert payload["scope"] == expected_granted, payload

        # The issued access token authenticates at the RS and lists the lean-5 tool surface. The
        # redirect_uri does NOT affect this bearer call, so every shape completes all the way to /mcp.
        result = _mcp_tools_list(client, payload["access_token"])
        names = {t["name"] for t in result["result"]["tools"]}
        assert names == LEAN5, f"/mcp tools/list != lean-5: {sorted(names)}"


# The real-client registration shapes this gate MUST cover — (case_id, scope_at_register, redirect_uri).
# scope_at_register=None means the `scope` field is OMITTED entirely (the ChatGPT/Claude.ai default that
# shipped the invalid_scope bug); the https case is a real hosted-connector callback (non-loopback). When
# you onboard a new client, ADD its registration shape here — do not fork a near-duplicate test.
REAL_CLIENT_SHAPES = [
    pytest.param("read write", REDIRECT_URI, id="explicit_read_write"),
    pytest.param(None, REDIRECT_URI, id="no_scope"),  # ChatGPT/Claude.ai omit the scope field
    pytest.param("read write", "https://chatgpt.com/connector/oauth/e2e",
                 id="https_non_loopback_redirect"),  # real hosted-connector callback
]


@pytest.mark.parametrize("register_scope, redirect_uri", REAL_CLIENT_SHAPES)
def test_dcr_full_loop_real_client_shapes(oauth_as_client, register_scope, redirect_uri):
    """THE authoritative full loop, run across the shapes REAL MCP clients send by default — supersedes
    the single explicit-scope+loopback test AND the no-scope-only-to-consent regression by driving the
    WHOLE state machine (register → authorize → consent-approve → token → /mcp tools/list) for each:

      • explicit_read_write         — the original convenient shape (explicit scope + loopback http).
      • no_scope                    — REGRESSION for the LIVE ChatGPT/Claude.ai failure: the client
        OMITS the scope field, so on the pre-fix code the empty stored scope made the SDK's
        validate_scope allow-list empty → /authorize 302'd error=invalid_scope instead of reaching
        consent. The fix defaults an absent scope to the AS's full supported set; here it must run the
        ENTIRE loop and mint a token with granted scope "read write".
      • https_non_loopback_redirect — a real hosted-connector callback (https, non-loopback). Proves
        _redirect_ok ACCEPTS it (it should) and construct_redirect_uri builds that client callback
        correctly through consent → the code comes back on the https redirect → completes to /mcp.

    Each shape asserts: 201 register (public-only invariant), /authorize → CONSENT (never
    error=invalid_scope), approve → code on the client's own callback, /token → access+refresh + scope
    "read write", and authenticated /mcp tools/list == the lean-5 surface."""
    client, factory = oauth_as_client
    _run_full_loop(client, factory, register_scope=register_scope, redirect_uri=redirect_uri,
                   subject="oidc|dcr", email="dcr@x.io")


def test_authorize_omitting_scope_defaults_to_registered_scope(oauth_as_client):
    """LIVE-BUG FIX (Claude.ai ingest is read-only): Claude.ai's /authorize sends NO `scope` param at
    all (ChatGPT sends "read write"; Claude omits it). The SDK's authorize handler then calls
    client.validate_scope(None)→None, so AuthorizationParams.scopes is None; the pre-fix broker did
    `scope=" ".join(params.scopes or [])` → "" → the consent + minted token carried EMPTY scope → the
    token was read-only → authorize_brain blocked writes (Claude's ingest failed with
    "your Stoa token is read-only"), and in stoa's Connected Apps Claude showed a BLANK scope.

    An /authorize that omits `scope` means "grant me my registered scope" (standard OAuth). The fix
    defaults an absent request scope to the client's REGISTERED scope. This drives the FULL loop with
    a client registered "read write" that then hits /authorize WITHOUT scope, and asserts the consent
    + minted token carry the FULL "read write" (a write-capable token), not empty/read-only."""
    client, factory = oauth_as_client
    _run_full_loop(client, factory, register_scope="read write", redirect_uri=REDIRECT_URI,
                   subject="oidc|claude", email="claude@x.io",
                   authorize_scope=None, expected_granted="read write")


def test_wrong_pkce_verifier_is_rejected_at_token(oauth_as_client):
    """Negative pin: a code exchanged with a code_verifier that does NOT hash to the challenge is
    rejected invalid_grant (PKCE is actually enforced, not decorative)."""
    client, factory = oauth_as_client
    _seed_owner(factory, subject="oidc|pkce", email="pkce@x.io")
    _verifier, challenge = _pkce()
    other_verifier, _other = _pkce()  # a DIFFERENT verifier → wrong hash

    with client:
        client_id = _register_public_client(client, scope="read")
        _login(client, "oidc|pkce", "pkce@x.io")
        rid = _authorize_to_consent(client, client_id, challenge, scope="read")
        csrf = client.app.state.session_store.csrf_for(client.cookies.get(COOKIE_NAME))
        approve = client.post(f"/api/oauth/consent/{rid}", json={"approve": True},
                              headers={"Origin": SAME_ORIGIN, "X-CSRF-Token": csrf})
        code = parse_qs(urlsplit(approve.json()["redirect_to"]).query)["code"][0]
        bad = client.post("/token", data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI,
            "client_id": client_id, "code_verifier": other_verifier})
        assert bad.status_code == 400, bad.text
        assert bad.json()["error"] == "invalid_grant", bad.text


def test_refresh_grant_rotates_after_dcr(oauth_as_client):
    """The refresh leg of the full loop: after the authorization-code exchange, the issued
    refresh_token trades for a NEW access_token (rotation), and that new access_token also opens
    /mcp — proving the refresh grant end-to-end, not just the initial code exchange."""
    client, factory = oauth_as_client
    _seed_owner(factory, subject="oidc|refresh", email="refresh@x.io")
    verifier, challenge = _pkce()

    with client:
        client_id = _register_public_client(client, scope="read write")
        _login(client, "oidc|refresh", "refresh@x.io")
        rid = _authorize_to_consent(client, client_id, challenge, scope="read write")
        csrf = client.app.state.session_store.csrf_for(client.cookies.get(COOKIE_NAME))
        approve = client.post(f"/api/oauth/consent/{rid}", json={"approve": True},
                              headers={"Origin": SAME_ORIGIN, "X-CSRF-Token": csrf})
        code = parse_qs(urlsplit(approve.json()["redirect_to"]).query)["code"][0]
        first = client.post("/token", data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI,
            "client_id": client_id, "code_verifier": verifier}).json()

        refreshed = client.post("/token", data={
            "grant_type": "refresh_token", "refresh_token": first["refresh_token"],
            "client_id": client_id})
        assert refreshed.status_code == 200, refreshed.text
        rp = refreshed.json()
        assert rp["access_token"] and rp["access_token"] != first["access_token"], rp
        assert rp.get("refresh_token"), rp  # a fresh refresh token is issued (rotation)

        result = _mcp_tools_list(client, rp["access_token"])
        names = {t["name"] for t in result["result"]["tools"]}
        assert names == LEAN5, f"/mcp tools/list (post-refresh) != lean-5: {sorted(names)}"


def test_register_overlong_client_name_is_truncated_not_500(oauth_as_client):
    """Re-attack follow-up (CONFIRMED): the unauthenticated + open /register endpoint must not turn
    an over-long client_name into a RAW HTTP 500. client_name is String(255); a body with a 256- or
    300-char client_name previously flushed a too-wide row → StringDataRightTruncation poisoned the
    transaction → PendingRollbackError escaped as a raw 500. The fix TRUNCATES the cosmetic display
    label to 255 (a client must not fail to onboard over a long display name), so /register 201s and
    the stored client_name is exactly 255 chars. A 255-char name is unchanged."""
    from stoa.models import OAuthClient
    client, factory = oauth_as_client

    with client:
        for length in (255, 256, 300):
            r = client.post("/register", json={
                "redirect_uris": [REDIRECT_URI],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
                "client_name": "N" * length,
                "scope": "read",
            })
            assert r.status_code == 201, f"len={length}: {r.status_code} {r.text}"
            cid = r.json()["client_id"]
            expected = "N" * min(length, 255)
            s = factory()
            try:
                row = s.get(OAuthClient, cid)
                assert row is not None, f"len={length}: client not persisted"
                assert row.client_name == expected, (
                    f"len={length}: stored name len={len(row.client_name)} != {len(expected)}")
                assert len(row.client_name) <= 255
            finally:
                s.close()


# A tiny always-run guard so the module has a DB-free sanity check (mirrors the lean-5 contract used
# elsewhere) — proves the surface constant this file asserts against matches the real server build.
def test_lean5_matches_server_build():
    import asyncio
    from stoa.config import Settings
    from stoa.mcp.server import build_mcp_server
    mcp = build_mcp_server(settings=Settings(), session_factory=None, providers=None,
                           with_http_auth=False)
    assert {t.name for t in asyncio.run(mcp.list_tools())} == LEAN5
