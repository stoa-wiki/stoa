"""The in-app OAuth consent flow (API routes under /api/oauth).

These tests drive the REAL guards end-to-end — a real oidc session cookie (so current_identity
resolves via the cookie path AND csrf_protect actually fires on the cookie-authed writes), mirroring
tests/test_sec_csrf.py's `_oidc_login`. The `oauth_as_client` fixture yields (client, factory) for an
AS-active app (auth_mode=oidc, oauth_as_enabled=True, public origin https://demo.example.com); routes
are mounted under /api, so paths carry the /api prefix explicitly (the fixture client is a plain
TestClient, not the _ApiPrefixClient wrapper).
"""

from sqlalchemy import select

from stoa.auth.session import COOKIE_NAME
from stoa.models import ApiToken, Identity as IdentityRow
from stoa.oauth import store
from stoa.oauth.consent import PendingAuth

# TestClient's default base is http://testserver → a same-origin write uses this Origin. The fixture's
# configured public origin (https://demo.example.com) is ALSO an allowed origin; base_url is simplest.
SAME_ORIGIN = "http://testserver"


def _seed_identity(factory, subject: str, email: str, is_owner: bool = True):
    """Persist an identity row (the same subject current_identity will resolve from the cookie).
    Returns the identity id."""
    s = factory()
    row = IdentityRow(subject=subject, email=email, is_owner=is_owner)
    s.add(row)
    s.commit()
    iid = row.id
    s.close()
    return iid


def _login(client, subject: str, email: str) -> tuple[str, str]:
    """Create a real server-side oidc session, set its cookie on the client, and return (sid, csrf)
    — the csrf being exactly what GET /api/auth/csrf would hand the SPA."""
    store_ = client.app.state.session_store
    sid = store_.create(subject=subject, email=email, display_name=email)
    client.cookies.set(COOKIE_NAME, sid)
    return sid, store_.csrf_for(sid)


def _seed_client(factory, client_id: str, name: str, redirect_uri: str):
    s = factory()
    store.save_client(s, client_id=client_id, client_secret=None, redirect_uris=[redirect_uri],
                      token_endpoint_auth_method="none", grant_types=["authorization_code"],
                      response_types=["code"], scope="read write", client_name=name, owner_id=None)
    s.commit()
    s.close()


# --- 1. GET consent details requires login (no cookie → 401) ---------------------------------------
def test_consent_details_requires_login(oauth_as_client):
    client, _factory = oauth_as_client
    client.cookies.clear()
    r = client.get("/api/oauth/consent/does-not-matter")
    assert r.status_code == 401, r.text


# --- 2. GET consent details (logged in) returns the fields --------------------------------------------
def test_consent_details_returns_fields(oauth_as_client):
    client, factory = oauth_as_client
    _seed_identity(factory, "oidc|me", "me@x.io")
    _login(client, "oidc|me", "me@x.io")
    try:
        pa = PendingAuth(client_id="cid", redirect_uri="https://app.example.com/cb",
                         scope="read write", resource="https://demo.example.com/mcp",
                         code_challenge="chal", state="st8", client_name="Cool Client")
        rid = client.app.state.oauth_provider.stash.put(pa)
        r = client.get(f"/api/oauth/consent/{rid}")
        assert r.status_code == 200, r.text
        b = r.json()
        assert b["client_name"] == "Cool Client"
        assert b["scope"] == "read write"
        assert b["scope_human"] == "Read your brains and add to them"
        assert b["redirect_host"] == "app.example.com"
        assert b["loopback"] is False
    finally:
        client.cookies.clear()


def test_consent_details_read_only_scope_human_and_loopback(oauth_as_client):
    client, factory = oauth_as_client
    _seed_identity(factory, "oidc|me", "me@x.io")
    _login(client, "oidc|me", "me@x.io")
    try:
        pa = PendingAuth(client_id="cid", redirect_uri="http://127.0.0.1:9876/callback",
                         scope="read", resource=None, code_challenge="chal", state=None,
                         client_name="Local Client")
        rid = client.app.state.oauth_provider.stash.put(pa)
        b = client.get(f"/api/oauth/consent/{rid}").json()
        assert b["scope_human"] == "Read your brains"
        assert b["redirect_host"] == "127.0.0.1"
        assert b["loopback"] is True
    finally:
        client.cookies.clear()


def test_consent_details_unknown_rid_404(oauth_as_client):
    client, factory = oauth_as_client
    _seed_identity(factory, "oidc|me", "me@x.io")
    _login(client, "oidc|me", "me@x.io")
    try:
        r = client.get("/api/oauth/consent/never-stashed")
        assert r.status_code == 404
        assert "expired" in r.json()["detail"].lower()
    finally:
        client.cookies.clear()


# --- 3. POST approve mints a code + returns redirect_to?code=&state= ----------------------------------
def test_approve_mints_code(oauth_as_client):
    client, factory = oauth_as_client
    me_id = _seed_identity(factory, "oidc|me", "me@x.io")
    _seed_client(factory, "cid", "Cool Client", "https://app.example.com/cb")
    _sid, csrf = _login(client, "oidc|me", "me@x.io")
    try:
        pa = PendingAuth(client_id="cid", redirect_uri="https://app.example.com/cb",
                         scope="read write", resource="https://demo.example.com/mcp",
                         code_challenge="chal", state="st8", client_name="Cool Client")
        rid = client.app.state.oauth_provider.stash.put(pa)
        r = client.post(f"/api/oauth/consent/{rid}", json={"approve": True},
                        headers={"Origin": SAME_ORIGIN, "X-CSRF-Token": csrf})
        assert r.status_code == 200, r.text
        redirect_to = r.json()["redirect_to"]
        assert redirect_to.startswith("https://app.example.com/cb")
        assert "code=" in redirect_to
        assert "state=st8" in redirect_to
        # consent was actually granted + persisted for this owner.
        s = factory()
        try:
            cons = store.list_consents(s, owner_id=me_id)
            assert [c.client_id for c in cons] == ["cid"]
            assert cons[0].scope == "read write"
        finally:
            s.close()
    finally:
        client.cookies.clear()


def test_approve_is_single_use(oauth_as_client):
    """The stash entry is POPPED on approve — a replay of the same rid must 404."""
    client, factory = oauth_as_client
    _seed_identity(factory, "oidc|me", "me@x.io")
    _seed_client(factory, "cid", "Cool Client", "https://app.example.com/cb")
    _sid, csrf = _login(client, "oidc|me", "me@x.io")
    try:
        pa = PendingAuth(client_id="cid", redirect_uri="https://app.example.com/cb",
                         scope="read", resource=None, code_challenge="chal", state="s",
                         client_name="Cool Client")
        rid = client.app.state.oauth_provider.stash.put(pa)
        hdr = {"Origin": SAME_ORIGIN, "X-CSRF-Token": csrf}
        assert client.post(f"/api/oauth/consent/{rid}", json={"approve": True}, headers=hdr).status_code == 200
        assert client.post(f"/api/oauth/consent/{rid}", json={"approve": True}, headers=hdr).status_code == 404
    finally:
        client.cookies.clear()


# --- 4. POST deny returns redirect_to?error=access_denied&state= --------------------------------------
def test_deny_returns_access_denied(oauth_as_client):
    client, factory = oauth_as_client
    _seed_identity(factory, "oidc|me", "me@x.io")
    _seed_client(factory, "cid", "Cool Client", "https://app.example.com/cb")
    _sid, csrf = _login(client, "oidc|me", "me@x.io")
    try:
        pa = PendingAuth(client_id="cid", redirect_uri="https://app.example.com/cb",
                         scope="read", resource=None, code_challenge="chal", state="st8",
                         client_name="Cool Client")
        rid = client.app.state.oauth_provider.stash.put(pa)
        r = client.post(f"/api/oauth/consent/{rid}", json={"approve": False},
                        headers={"Origin": SAME_ORIGIN, "X-CSRF-Token": csrf})
        assert r.status_code == 200, r.text
        redirect_to = r.json()["redirect_to"]
        assert redirect_to.startswith("https://app.example.com/cb")
        assert "error=access_denied" in redirect_to
        assert "state=st8" in redirect_to
        assert "code=" not in redirect_to
    finally:
        client.cookies.clear()


# --- 5. POST approve WITHOUT the CSRF token → 403 (csrf_protect fires on the cookie-authed write) ------
def test_approve_without_csrf_token_is_403(oauth_as_client):
    client, factory = oauth_as_client
    _seed_identity(factory, "oidc|me", "me@x.io")
    _seed_client(factory, "cid", "Cool Client", "https://app.example.com/cb")
    _login(client, "oidc|me", "me@x.io")  # cookie set, but we send NO X-CSRF-Token
    try:
        pa = PendingAuth(client_id="cid", redirect_uri="https://app.example.com/cb",
                         scope="read", resource=None, code_challenge="chal", state="s",
                         client_name="Cool Client")
        rid = client.app.state.oauth_provider.stash.put(pa)
        r = client.post(f"/api/oauth/consent/{rid}", json={"approve": True},
                        headers={"Origin": SAME_ORIGIN})
        assert r.status_code == 403, r.text
        assert "csrf" in r.json()["detail"].lower()
    finally:
        client.cookies.clear()


# --- 6. PINNED: DELETE connected-apps revokes ONLY the caller's tokens (RFC 7009 client-ownership) -----
def test_disconnect_revokes_only_callers_tokens(oauth_as_client):
    client, factory = oauth_as_client
    a_id = _seed_identity(factory, "oidc|A", "a@x.io", is_owner=True)
    b_id = _seed_identity(factory, "oidc|B", "b@x.io", is_owner=False)
    _seed_client(factory, "cid", "Shared Client", "https://app.example.com/cb")
    # A and B each hold an OAuth access token for the SAME client "cid".
    s = factory()
    store.grant_consent(s, owner_id=a_id, client_id="cid", scope="read")
    s.add(ApiToken(identity_id=a_id, token_hash="a" * 64, client_id="cid", kind="oauth_access", scope="read"))
    s.add(ApiToken(identity_id=b_id, token_hash="b" * 64, client_id="cid", kind="oauth_access", scope="read"))
    s.commit()
    s.close()
    _sid, csrf = _login(client, "oidc|A", "a@x.io")
    try:
        r = client.delete("/api/oauth/connected-apps/cid",
                          headers={"Origin": SAME_ORIGIN, "X-CSRF-Token": csrf})
        assert r.status_code == 200, r.text
        assert r.json() == {"ok": True}
        s = factory()
        try:
            a_tok = s.execute(select(ApiToken).where(ApiToken.identity_id == a_id)).scalars().first()
            b_tok = s.execute(select(ApiToken).where(ApiToken.identity_id == b_id)).scalars().first()
            assert a_tok.revoked_at is not None, "A's token for cid MUST be revoked"
            assert b_tok.revoked_at is None, "B's token for cid MUST NOT be touched (client-ownership)"
            # A's consent is revoked too.
            assert store.active_consent(s, owner_id=a_id, client_id="cid") is None
        finally:
            s.close()
    finally:
        client.cookies.clear()


# --- 7. GET connected-apps lists active consents (excludes revoked) ------------------------------------
def test_connected_apps_lists_active_excludes_revoked(oauth_as_client):
    client, factory = oauth_as_client
    me_id = _seed_identity(factory, "oidc|me", "me@x.io")
    _seed_client(factory, "cid1", "Active Client", "https://a.example.com/cb")
    _seed_client(factory, "cid2", "Revoked Client", "https://b.example.com/cb")
    s = factory()
    store.grant_consent(s, owner_id=me_id, client_id="cid1", scope="read write")
    store.grant_consent(s, owner_id=me_id, client_id="cid2", scope="read")
    store.revoke_consent(s, owner_id=me_id, client_id="cid2")
    s.commit()
    s.close()
    _login(client, "oidc|me", "me@x.io")
    try:
        r = client.get("/api/oauth/connected-apps")
        assert r.status_code == 200, r.text
        apps = r.json()
        assert [a["client_id"] for a in apps] == ["cid1"]
        app = apps[0]
        assert app["client_name"] == "Active Client"
        assert app["scope"] == "read write"
        assert isinstance(app["granted_at"], str) and app["granted_at"]
    finally:
        client.cookies.clear()


def test_connected_apps_requires_login(oauth_as_client):
    client, _factory = oauth_as_client
    client.cookies.clear()
    assert client.get("/api/oauth/connected-apps").status_code == 401
