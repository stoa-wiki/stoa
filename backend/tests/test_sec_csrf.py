"""Red-team CSRF fix for auth.

The session store minted a synchronizer token (`_Entry.csrf`) but NOTHING enforced it and the SPA
sent none — only `SameSite=Lax` protected cookie-authed writes. csrf_protect now requires, on a
cookie session + unsafe method, BOTH a same-origin Origin/Referer AND the X-CSRF-Token header equal
to the session's server-side token. The bearer/PAT path stays exempt (an attacker can't set the
Authorization header), and none-mode is a complete no-op.

Idioms mirror tests/test_sec_authz_hardening.py: flip `deps._settings.auth_mode`, log in a REAL
oidc session via `session_store.create` + set the cookie on `client_db._c`, always reset to none-mode
in a finally so later tests/fixtures see the default no-op path. `/brains` (create) is the write probe
— it's on a PROTECTED router (so it carries the csrf_protect router dep) and, with the fake provider,
create's provider-gate is skipped, so it reaches the DB and returns 201 once CSRF passes.
"""

from stoa.api import deps
from stoa.auth.session import COOKIE_NAME

# TestClient's default base is http://testserver, so a same-origin request uses this Origin.
SAME_ORIGIN = "http://testserver"


def _oidc_login(client_db, subject: str, email: str) -> str:
    """Create a real oidc server-side session and set its cookie on the wrapped client. Returns the
    sid so the test can look up the matching csrf token via the store (what /auth/csrf would hand
    the SPA)."""
    store = client_db._stoa_app.state.session_store
    sid = store.create(subject=subject, email=email, display_name=email)
    client_db._c.cookies.set(COOKIE_NAME, sid)
    return sid


def test_cookie_write_without_csrf_token_is_403(client_db, monkeypatch):
    """oidc mode, valid session cookie, POST a write route with NO X-CSRF-Token → 403 (CSRF blocked).
    This is the finding: pre-fix the same request succeeded because nothing enforced the token."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    _oidc_login(client_db, subject="oidc|me", email="me@x.io")
    try:
        r = client_db.post("/brains", json={"name": "x"}, headers={"Origin": SAME_ORIGIN})
        assert r.status_code == 403, "cookie write with no CSRF token must be blocked"
        assert "csrf" in r.json()["detail"].lower()
    finally:
        client_db._c.cookies.clear()
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_cookie_write_with_valid_csrf_token_passes_gate(client_db, monkeypatch):
    """oidc mode, valid session + correct token (as /auth/csrf hands it) + same-origin Origin →
    passes the CSRF gate (NOT 403-csrf). Asserts the request gets past CSRF (200/201/422 by body),
    proving the gate lets a legitimate SPA write through."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    _oidc_login(client_db, subject="oidc|me", email="me@x.io")
    try:
        # The SPA reads the token from GET /auth/csrf (server-side session token).
        tok = client_db.get("/auth/csrf").json()["csrf"]
        assert tok, "logged-in session must expose a csrf token"
        r = client_db.post("/brains", json={"name": "x"},
                            headers={"Origin": SAME_ORIGIN, "X-CSRF-Token": tok})
        assert r.status_code != 403, f"legitimate cookie write must pass CSRF, got {r.status_code}"
        # Sanity: it actually reached the route (created a brain / a validation error, not a CSRF 403).
        assert r.status_code in (200, 201, 422), r.text
    finally:
        client_db._c.cookies.clear()
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_cross_origin_write_is_403(client_db, monkeypatch):
    """oidc mode, valid session cookie, a cross-origin Origin header + (even a correct) token → 403
    bad origin. The Origin check fails before the token is consulted, so a forged cross-site request
    from evil.com is rejected regardless of any token it manages to guess/leak."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    _oidc_login(client_db, subject="oidc|me", email="me@x.io")
    try:
        tok = client_db.get("/auth/csrf").json()["csrf"]
        r = client_db.post("/brains", json={"name": "x"},
                           headers={"Origin": "https://evil.com", "X-CSRF-Token": tok})
        assert r.status_code == 403, "cross-origin cookie write must be blocked"
        assert "origin" in r.json()["detail"].lower()
    finally:
        client_db._c.cookies.clear()
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_bearer_write_is_exempt_from_csrf(client_db, monkeypatch):
    """Bearer/PAT path is CSRF-exempt (a cross-site attacker can't set Authorization). A write with a
    bearer token and NO csrf token must NOT be blocked by CSRF — it proceeds to normal authz. We use a
    real write-scoped PAT on a brain the identity owns, so past-CSRF the request succeeds (202)."""
    from stoa.auth.tokens import mint_token
    from stoa.models import Brain, Identity as IdentityRow
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); s.add(me); s.commit()
    brain = Brain(name="mine", owner_id=me.id); s.add(brain); s.commit()
    raw, _ = mint_token(s, me.id, name="cli", scope="write"); s.commit()
    bid = str(brain.id); s.close()
    try:
        # No X-CSRF-Token, no Origin — a bearer write must sail past CSRF to the route.
        r = client_db.post(f"/brains/{bid}/reembed", headers={"Authorization": f"Bearer {raw}"},
                           json={"embed_model_id": "x"})
        assert r.status_code != 403, f"bearer write must be CSRF-exempt, got {r.status_code}: {r.text}"
    finally:
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_none_mode_write_without_csrf_is_no_op(client_db):
    """none-mode (default): CSRF is a complete no-op. A write with no csrf token and no Origin must
    NOT be blocked — the local single-user path is byte-identical to before the guard."""
    r = client_db.post("/brains", json={"name": "local"})
    assert r.status_code != 403, "none-mode must not enforce CSRF"
    assert r.status_code in (200, 201, 422), r.text


# --- Red-team VERIFICATION: two proven bypasses of the guard itself --------------------------------

def test_junk_bearer_plus_cookie_still_csrf_protected(client_db, monkeypatch):
    """BYPASS 1 (HIGH): the guard exempted ANY request whose Authorization header merely STARTED with
    'bearer ' (a prefix check, no validation). But current_identity treats a bad bearer as None and
    falls through to authorize via the session COOKIE. So an attacker could send `Bearer garbage` +
    the victim's cookie, cross-origin, with no X-CSRF-Token → csrf_protect skipped (saw 'bearer'),
    current_identity authorized on the cookie → the write landed. The fix: enforce whenever a session
    COOKIE is present, regardless of any Authorization header. Here → must be 403."""
    from stoa.models import Identity as IdentityRow
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); s.add(me); s.commit(); s.close()
    _oidc_login(client_db, subject="oidc|me", email="me@x.io")
    try:
        # junk bearer + cookie + cross-origin + NO csrf token → must be blocked (403), not authorized.
        r = client_db.post("/brains", json={"name": "x"},
                           headers={"Authorization": "Bearer stoa_pat_bogus",
                                    "Origin": "https://evil.example.com"})
        assert r.status_code == 403, "junk-bearer must not let a cookie write skip CSRF"
    finally:
        client_db._c.cookies.clear()
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_junk_bearer_no_cookie_is_401_not_csrf(client_db, monkeypatch):
    """The junk-bearer WITHOUT a cookie has nothing to authorize on: csrf_protect exempts it (no
    cookie), and current_identity rejects the bogus token → 401 (correct), NOT a CSRF 403. Confirms
    the ordering degrades sensibly for the no-cookie attacker."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    try:
        r = client_db.post("/brains", json={"name": "x"},
                           headers={"Authorization": "Bearer stoa_pat_bogus",
                                    "Origin": "https://evil.example.com"})
        assert r.status_code == 401, f"junk bearer + no cookie must 401 (bad credential), got {r.status_code}"
    finally:
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_auth_router_writes_are_csrf_protected(client_db, monkeypatch):
    """BYPASS 2 (HIGH): the public `auth` router hosts cookie-authable state-changers (POST /auth/tokens,
    grants add/remove, /auth/logout) with NO csrf_protect — so a cross-origin cookie ride minted a PAT
    (201) / added an attacker grant. The fix: a per-route Depends(csrf_protect) on each auth-router write.
    Here → the token-mint must 403 for a cookie session with no csrf token, cross-origin."""
    from stoa.models import Identity as IdentityRow
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); s.add(me); s.commit(); s.close()
    _oidc_login(client_db, subject="oidc|me", email="me@x.io")
    try:
        r = client_db.post("/auth/tokens", json={"name": "x", "scope": "write"},
                           headers={"Origin": "https://evil.example.com"})
        assert r.status_code == 403, "auth-router token mint must enforce CSRF for a cookie session"
        # The grant-add write must also be guarded (the other proven exploit).
        r_grant = client_db.post("/auth/brains/00000000-0000-0000-0000-000000000000/grants",
                                 json={"email": "attacker@x.io", "role": "write"},
                                 headers={"Origin": "https://evil.example.com"})
        assert r_grant.status_code == 403, "auth-router grant add must enforce CSRF for a cookie session"
    finally:
        client_db._c.cookies.clear()
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_auth_router_write_succeeds_with_valid_csrf(client_db, monkeypatch):
    """The SPA must still be able to mint a token: a same-origin request with the correct X-CSRF-Token
    (as GET /auth/csrf hands it) SUCCEEDS. Proves the auth-router guard didn't break legitimate use."""
    from stoa.models import Identity as IdentityRow
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); s.add(me); s.commit(); s.close()
    sid = _oidc_login(client_db, subject="oidc|me", email="me@x.io")
    try:
        tok = client_db._stoa_app.state.session_store.csrf_for(sid)
        r = client_db.post("/auth/tokens", json={"name": "cli", "scope": "read"},
                           headers={"Origin": SAME_ORIGIN, "X-CSRF-Token": tok})
        assert r.status_code == 201, f"legitimate SPA token mint must succeed, got {r.status_code}: {r.text}"
        assert r.json()["token"].startswith("stoa_pat_")
    finally:
        client_db._c.cookies.clear()
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


# --- Behind-a-reverse-proxy / CDN: the app's own base_url is NOT the browser-facing origin ---------
#
# Production bug (CloudFront in front of the ALB): CloudFront's AllViewerExceptHostHeader origin
# policy STRIPS the viewer Host header and the CF->ALB leg is plain HTTP with no --proxy-headers, so
# request.base_url = http://<internal-alb-dns>/ while the browser Origin = https://<cf-domain>. The
# base_url same-origin check then rejected EVERY cookie write ("CSRF: bad origin"), even legit ones.
# The fix: the app learns its PUBLIC origin from CONFIG (never from spoofable X-Forwarded-* headers)
# and accepts an Origin matching EITHER its own base_url OR that configured public origin.
#
# TestClient's base_url is http://testserver, so setting the public origin to https://cf.example.com
# models the topology exactly: Origin (cf.example.com) != base_url (testserver).
CF_ORIGIN = "https://cf.example.com"


def test_cookie_write_from_configured_public_origin_passes(client_db, monkeypatch):
    """Test A (explicit config): behind CloudFront, STOA_AUTH_PUBLIC_ORIGIN names the browser-facing
    origin. A cookie write whose Origin == that configured public origin (but != the app's own
    base_url) MUST pass CSRF. This FAILS pre-fix (base_url is http://testserver, Origin is
    https://cf.example.com → 403 'bad origin') and PASSES after the fix. This is the exact prod bug."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    monkeypatch.setattr(deps._settings, "auth_public_origin", CF_ORIGIN, raising=False)
    sid = _oidc_login(client_db, subject="oidc|me", email="me@x.io")
    try:
        tok = client_db._stoa_app.state.session_store.csrf_for(sid)
        r = client_db.post("/brains", json={"name": "x"},
                           headers={"Origin": CF_ORIGIN, "X-CSRF-Token": tok})
        assert r.status_code != 403, (
            f"cookie write from the configured public origin must pass CSRF, got {r.status_code}: {r.text}")
        assert r.status_code in (200, 201, 422), r.text
    finally:
        client_db._c.cookies.clear()
        monkeypatch.setattr(deps._settings, "auth_public_origin", "", raising=False)
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_cookie_write_public_origin_derived_from_oidc_redirect_url_passes(client_db, monkeypatch):
    """Test A (fallback): with auth_public_origin EMPTY but auth_oidc_redirect_url set (as the deploy
    already sets it: https://cf.example.com/api/auth/callback), the public origin is DERIVED from the
    redirect URL's scheme://host so the CSRF check can't silently drift from what the deploy knows.
    Same prod scenario, sourced from the OIDC redirect URL instead of an explicit override."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    monkeypatch.setattr(deps._settings, "auth_public_origin", "", raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_redirect_url",
                        CF_ORIGIN + "/api/auth/callback", raising=False)
    sid = _oidc_login(client_db, subject="oidc|me", email="me@x.io")
    try:
        tok = client_db._stoa_app.state.session_store.csrf_for(sid)
        r = client_db.post("/brains", json={"name": "x"},
                           headers={"Origin": CF_ORIGIN, "X-CSRF-Token": tok})
        assert r.status_code != 403, (
            f"cookie write from the oidc-redirect-derived public origin must pass CSRF, "
            f"got {r.status_code}: {r.text}")
        assert r.status_code in (200, 201, 422), r.text
    finally:
        client_db._c.cookies.clear()
        monkeypatch.setattr(deps._settings, "auth_oidc_redirect_url", "", raising=False)
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_cross_origin_write_still_403_with_public_origin_configured(client_db, monkeypatch):
    """Test B (still-safe): configuring a public origin must NOT open a cross-origin hole. With
    STOA_AUTH_PUBLIC_ORIGIN=https://cf.example.com set, a write with Origin: https://evil.com (which
    matches NEITHER base_url NOR the public origin) + a correct token → still 403 'bad origin'. Proves
    the allowlist stays a strict scheme+host+port match against exactly {base_url, public_origin}."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    monkeypatch.setattr(deps._settings, "auth_public_origin", CF_ORIGIN, raising=False)
    sid = _oidc_login(client_db, subject="oidc|me", email="me@x.io")
    try:
        tok = client_db._stoa_app.state.session_store.csrf_for(sid)
        r = client_db.post("/brains", json={"name": "x"},
                           headers={"Origin": "https://evil.com", "X-CSRF-Token": tok})
        assert r.status_code == 403, "a genuinely cross-origin write must stay blocked"
        assert "origin" in r.json()["detail"].lower()
    finally:
        client_db._c.cookies.clear()
        monkeypatch.setattr(deps._settings, "auth_public_origin", "", raising=False)
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_cookie_write_same_base_url_still_passes_without_public_origin(client_db, monkeypatch):
    """Test C (base_url path preserved): with NO public origin configured (local/direct-serve, the
    default), a same-origin write (Origin == base_url == http://testserver) + token still passes.
    The existing same-origin behavior is untouched when auth_public_origin is empty."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    monkeypatch.setattr(deps._settings, "auth_public_origin", "", raising=False)
    sid = _oidc_login(client_db, subject="oidc|me", email="me@x.io")
    try:
        tok = client_db._stoa_app.state.session_store.csrf_for(sid)
        r = client_db.post("/brains", json={"name": "x"},
                           headers={"Origin": SAME_ORIGIN, "X-CSRF-Token": tok})
        assert r.status_code != 403, (
            f"same-origin write must still pass with no public origin configured, got {r.status_code}")
        assert r.status_code in (200, 201, 422), r.text
    finally:
        client_db._c.cookies.clear()
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_malformed_origin_port_is_clean_403_not_500(client_db, monkeypatch):
    """Resiliency: a malformed port in the Origin header (e.g. https://cf.example.com:notaport) makes
    urlsplit(...).port raise ValueError inside the scheme+host+port comparison. It fails CLOSED (the
    write is rejected — no bypass), but a raw HTTP 500 on attacker/garbage input is a resiliency gap on
    a security path. The guard must treat a malformed origin as NOT a match → the normal 403
    'CSRF: bad origin', never a 500. Watch this fail (500) before the fix, pass (403) after."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    monkeypatch.setattr(deps._settings, "auth_public_origin", CF_ORIGIN, raising=False)
    sid = _oidc_login(client_db, subject="oidc|me", email="me@x.io")
    try:
        tok = client_db._stoa_app.state.session_store.csrf_for(sid)
        r = client_db.post("/brains", json={"name": "x"},
                           headers={"Origin": "https://cf.example.com:notaport", "X-CSRF-Token": tok})
        assert r.status_code == 403, f"malformed origin must be a clean 403, not {r.status_code}"
        assert "origin" in r.json()["detail"].lower()
    finally:
        client_db._c.cookies.clear()
        monkeypatch.setattr(deps._settings, "auth_public_origin", "", raising=False)
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_malformed_referer_port_is_clean_403_not_500(client_db, monkeypatch):
    """Same resiliency guarantee via the Referer fallback: no Origin header, but a Referer with a
    malformed port. Must be a clean 403 'CSRF: bad origin', never a 500."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    monkeypatch.setattr(deps._settings, "auth_public_origin", CF_ORIGIN, raising=False)
    sid = _oidc_login(client_db, subject="oidc|me", email="me@x.io")
    try:
        tok = client_db._stoa_app.state.session_store.csrf_for(sid)
        r = client_db.post("/brains", json={"name": "x"},
                           headers={"Referer": "https://cf.example.com:notaport/some/path",
                                    "X-CSRF-Token": tok})
        assert r.status_code == 403, f"malformed referer must be a clean 403, not {r.status_code}"
        assert "origin" in r.json()["detail"].lower()
    finally:
        client_db._c.cookies.clear()
        monkeypatch.setattr(deps._settings, "auth_public_origin", "", raising=False)
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
