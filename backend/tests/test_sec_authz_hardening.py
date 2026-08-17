"""Red-team hardening for auth (three findings, one coherent fix).

FINDING A (CRITICAL) — proxy/oidc identities were never persisted, so `owner_id` collapsed to None
in the authorization chokepoint, and `grant_role`'s `owner_id is None and brain.owner_id is None ->
'write'` "implicit owner" branch handed EVERY proxy/oidc caller write on EVERY NULL-owner brain.

FINDING B (CRITICAL) — the four /settings routes depended only on the DB session, with no
`current_identity` and no authz, so an unauthenticated caller in oidc/proxy mode could read config
and repoint the instance LLM provider (exfil to an attacker key).

Idioms mirror tests/test_auth_route_matrix.py / test_auth_dependency.py: flip
`deps._settings.auth_mode`, override `current_identity` via `client_db._stoa_app.dependency_overrides`,
always reset to none-mode at the end so later tests/fixtures see the default no-op path.
"""

from stoa.api import deps
from stoa.auth.deps import current_identity
from stoa.auth.identity import Identity
from stoa.auth.session import COOKIE_NAME


def _oidc_login(client_db, subject: str, email: str) -> str:
    """Log in a real oidc session (server-side session cookie) so current_identity runs the FULL
    path — including the persist step — exactly as a browser would. Sets the cookie on the wrapped
    client and returns the sid (so a write test can attach the matching CSRF token — see _csrf).
    Distinct from dependency_overrides: this exercises the real persistence, which is the whole point
    of the Finding-A proof (a genuinely-persisted distinct identity must still not inherit
    implicit-owner write on a NULL-owner brain)."""
    store = client_db._stoa_app.state.session_store
    sid = store.create(subject=subject, email=email, display_name=email)
    client_db._c.cookies.set(COOKIE_NAME, sid)
    return sid


def _csrf(client_db, sid: str) -> dict:
    """The CSRF headers (same-origin Origin + the session's synchronizer token) a real browser would
    send on a cookie-authed write. Needed so these Finding-A write probes clear the CSRF gate (fixed
    separately) and actually reach the AUTHZ boundary they exist to test — otherwise csrf_protect
    short-circuits at 403 before authorize_brain ever runs."""
    tok = client_db._stoa_app.state.session_store.csrf_for(sid)
    return {"Origin": "http://testserver", "X-CSRF-Token": tok}


def _null_owner_brain(client_db) -> str:
    """A brain with owner_id=NULL — i.e. a brain created the none-mode / local way (no owner). This
    is the exact shape that made the implicit-owner collapse dangerous: pre-auth brains have no
    owner, so a naive `owner_id is None` check treats every caller as their implicit owner."""
    from stoa.models import Brain
    s = client_db._stoa_session_factory()
    brain = Brain(name="local", owner_id=None)
    s.add(brain)
    s.commit()
    bid = str(brain.id)
    s.close()
    return bid


# --- FINDING A: proxy/oidc caller must NOT inherit implicit-owner write on a NULL-owner brain ------

def test_finding_a_foreign_identity_cannot_reach_null_owner_brain(client_db, monkeypatch):
    """A NULL-owner brain exists. A DISTINCT oidc caller who is not its owner and has no grant must
    get 404 on both read and write — NOT be treated as the brain's implicit owner. Pre-fix this
    returned 200/authorized because owner_id collapsed to None and grant_role granted implicit write.

    (After the fix, current_identity persists the caller's identity, so it resolves to a real
    owner_id; that real owner_id does not match the NULL-owner brain and no grant exists → 404.)

    Uses a REAL oidc session (not a dependency_override) so the full current_identity path — INCLUDING
    the persist step — runs, which is exactly the code under test: a genuinely-persisted distinct
    identity must still not inherit implicit-owner write on the NULL-owner brain."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    bid = _null_owner_brain(client_db)
    sid = _oidc_login(client_db, subject="oidc|attacker", email="attacker@x.io")
    try:
        r_read = client_db.get(f"/brains/{bid}")
        # PUT models is a pure write-authz probe (require_brain("write")) with no downstream bundle
        # side-effect, so it fails/passes cleanly on the authorization boundary itself. Attach the
        # CSRF headers so the write clears csrf_protect and reaches authz (the boundary under test).
        r_write = client_db.put(f"/brains/{bid}/models", json={"overrides": {"chat": "x"}},
                                headers=_csrf(client_db, sid))
        assert r_read.status_code == 404, "foreign caller must not READ a NULL-owner brain"
        assert r_write.status_code == 404, "foreign caller must not WRITE a NULL-owner brain"
    finally:
        client_db._c.cookies.clear()
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_finding_a_foreign_identity_not_in_visible_list(client_db, monkeypatch):
    """The chat/list path funnels through visible_brain_ids(owner_id). A foreign oidc caller must
    NOT see the NULL-owner brain in their visible set (pre-fix owner_id=None → the NULL-owner set)."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    bid = _null_owner_brain(client_db)
    sid = _oidc_login(client_db, subject="oidc|attacker2", email="attacker2@x.io")
    try:
        r = client_db.get("/brains")
        assert r.status_code == 200
        ids = {b["id"] for b in r.json()}
        assert bid not in ids, "NULL-owner brain must not be visible to a foreign identity"
        # And the chat path (which uses _brain_ids → visible set) must 404 on it. Attach CSRF headers
        # so this cookie-authed POST clears csrf_protect and reaches the visible-set authz.
        r_ask = client_db.post(f"/brains/{bid}/ask", json={"question": "hi"},
                               headers=_csrf(client_db, sid))
        assert r_ask.status_code == 404
    finally:
        client_db._c.cookies.clear()
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_finding_a_proxy_caller_is_persisted(client_db, monkeypatch):
    """The headline Finding-A case: a PROXY caller (identity from a trusted gateway header) must be
    PERSISTED by current_identity, so no owner_id=None collapse. We drive the real proxy path (trusted
    peer + identity header) through /auth/me, then assert an identities row now exists for that subject
    — pre-fix read_proxy_identity persisted NOTHING, which is what made every proxy user the implicit
    owner of every NULL-owner brain."""
    monkeypatch.setattr(deps._settings, "auth_mode", "proxy", raising=False)
    monkeypatch.setattr(deps._settings, "auth_proxy_header", "X-Auth-Request-Email", raising=False)
    # Trust every peer (the TestClient peer is 'testclient', not an IP) so the identity header is
    # honored; this mirrors the proxy unit tests' trusted-peer setup.
    monkeypatch.setattr(deps._settings, "auth_trusted_proxy_ips", "*", raising=False)
    monkeypatch.setattr(deps._settings, "auth_allow_untrusted_proxy", True, raising=False)
    try:
        r = client_db.get("/auth/me", headers={"X-Auth-Request-Email": "proxy-user@x.io"})
        assert r.status_code == 200
        assert r.json()["source"] == "proxy" and r.json()["email"] == "proxy-user@x.io"
        # The row must now exist (persisted on first sight).
        from stoa.repository_auth import get_identity_by_subject
        s = client_db._stoa_session_factory()
        try:
            row = get_identity_by_subject(s, "proxy|proxy-user@x.io")
            assert row is not None, "proxy caller must be persisted (no owner_id=None collapse)"
        finally:
            s.close()
    finally:
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
        monkeypatch.setattr(deps._settings, "auth_trusted_proxy_ips", "", raising=False)
        monkeypatch.setattr(deps._settings, "auth_allow_untrusted_proxy", False, raising=False)


# --- FINDING B: /settings routes must be authenticated (and mutations owner-only) ------------------

def test_finding_b_settings_unauthenticated_is_401(client_db, monkeypatch):
    """oidc mode, NO credential → GET/PUT /settings must be 401 (pre-fix: 200, config leak + repoint
    the instance LLM provider). These are instance-admin ops behind no auth."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    try:
        r_get = client_db.get("/settings")
        r_put = client_db.put("/settings", json={"llm_provider": "openai"})
        assert r_get.status_code == 401, "GET /settings must require auth in oidc mode"
        assert r_put.status_code == 401, "PUT /settings must require auth in oidc mode"
    finally:
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_finding_b_catalog_and_validate_unauthenticated_is_401(client_db, monkeypatch):
    """The other two settings routes are also instance ops — must not serve unauthenticated."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    try:
        r_cat = client_db.get("/models/catalog")
        r_val = client_db.post("/settings/validate-provider",
                               json={"provider": "openai", "model": "gpt-4o", "mode": "chat"})
        assert r_cat.status_code == 401, "GET /models/catalog must require auth in oidc mode"
        assert r_val.status_code == 401, "POST /settings/validate-provider must require auth"
    finally:
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_finding_b_non_owner_cannot_put_settings(client_db, monkeypatch):
    """An authenticated but NON-owner caller must be 403 on the mutating instance-admin op — a
    logged-in teammate must not be able to repoint the instance LLM provider."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|member", email="member@x.io", is_owner=False, source="oidc")
    try:
        r = client_db.put("/settings", json={"llm_provider": "openai"})
        assert r.status_code == 403, "a non-owner must not mutate instance settings"
        # A non-owner CAN read config (any authenticated caller may read).
        r_get = client_db.get("/settings")
        assert r_get.status_code == 200
    finally:
        client_db._stoa_app.dependency_overrides.pop(current_identity, None)
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


# --- none-mode must be byte-identical (the implicit owner is is_owner=True) ------------------------

def test_none_mode_settings_still_work(client_db):
    """In none-mode (default) the implicit owner (is_owner=True) still reads AND writes settings —
    require_owner passes, so the no-op path is unchanged."""
    r_get = client_db.get("/settings")
    assert r_get.status_code == 200
    r_put = client_db.put("/settings", json={"llm_provider": "fake"})
    assert r_put.status_code == 200
    r_cat = client_db.get("/models/catalog")
    assert r_cat.status_code == 200


def test_none_mode_local_brain_still_writable(client_db):
    """In none-mode the implicit owner still owns NULL-owner (local) brains with write — the
    hardening must not disturb the local single-user path."""
    bid = _null_owner_brain(client_db)
    r_read = client_db.get(f"/brains/{bid}")
    assert r_read.status_code == 200
    # A write route (PUT models) must succeed for the implicit owner — never blocked by authz.
    r_write = client_db.put(f"/brains/{bid}/models", json={"overrides": {"chat": "x"}})
    assert r_write.status_code not in (401, 403, 404)


# --- Part 3: systemic fail-closed default (belt-and-suspenders over per-route deps) ----------------

def test_part3_settings_route_fail_closed_in_oidc(client_db, monkeypatch):
    """Even independent of the per-route dep, a non-none mode must not serve /settings unauthenticated
    — the systemic guard is the net that would have caught Finding B had the route forgotten its dep."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    try:
        assert client_db.get("/settings").status_code == 401
    finally:
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_part3_public_routes_stay_open_in_oidc(client_db, monkeypatch):
    """The systemic guard must NOT lock the public allowlist: /auth/config and /health stay reachable
    unauthenticated in a non-none mode (else login itself is impossible)."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    try:
        assert client_db.get("/auth/config").status_code == 200
        assert client_db.get("/health").status_code == 200
    finally:
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
