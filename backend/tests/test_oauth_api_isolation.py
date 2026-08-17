"""OAuth-token / REST-`/api` isolation (red-team CRITICAL).

The PREFIX `stoa_pat` is SHARED by hand-minted PATs (kind "pat") and OAuth access/refresh tokens
(kind "oauth_access"/"oauth_refresh"), and `identity_from_bearer` resolves any live prefixed token by
its hash. Without a kind guard, an OAuth token minted for the `/mcp` surface (or a never-expiring
refresh token) would ALSO authenticate the whole `/api` REST surface — instance takeover + a path to
mint a permanent write-all PAT that survives connected-app revocation.

Fix under test:
  - identity_from_bearer(..., *, allow_oauth=False) — fail-closed: `/api` accepts ONLY kind "pat";
    "oauth_access" needs an explicit opt-in (the MCP surfaces), "oauth_refresh" is ALWAYS rejected.
  - POST /auth/tokens no-capability-amplification gate for bearer-authenticated callers (Part C).
"""

import uuid


def _mint_pair(session, *, scope="read"):
    """Seed an owner Identity + OAuthClient and mint an oauth access/refresh pair. Returns the pair."""
    from stoa.models import Identity as IdentityRow, OAuthClient
    from stoa.oauth.tokens import issue_token_pair
    me = IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True)
    session.add(me)
    session.add(OAuthClient(client_id="cid", redirect_uris=["https://a/cb"]))
    session.flush()
    pair = issue_token_pair(session, owner_id=me.id, client_id="cid", scope=scope,
                            resource="https://demo/mcp", access_ttl=3600)
    session.flush()
    return me, pair


# ---------------------------------------------------------------------------
# 1. identity_from_bearer unit contract (allow_oauth flag + no-stamp-on-reject)
# ---------------------------------------------------------------------------

def test_refresh_token_never_resolves(db_session):
    """An oauth_refresh token is NOT a bearer credential on ANY surface — None even with allow_oauth."""
    from stoa.auth.tokens import identity_from_bearer
    _, pair = _mint_pair(db_session)
    assert identity_from_bearer(db_session, pair.refresh_token) is None
    assert identity_from_bearer(db_session, pair.refresh_token, allow_oauth=True) is None


def test_oauth_access_rejected_by_default_allowed_on_optin(db_session):
    from stoa.auth.tokens import identity_from_bearer
    _, pair = _mint_pair(db_session)
    # default (used by /api) → PAT-only → oauth_access rejected.
    assert identity_from_bearer(db_session, pair.access_token) is None
    # explicit opt-in (the MCP surfaces) → oauth_access accepted.
    ident = identity_from_bearer(db_session, pair.access_token, allow_oauth=True)
    assert ident is not None and ident.subject == "oidc|owner" and ident.source == "token"


def test_unknown_kind_rejected_failclosed(db_session):
    """Fix A: the kind gate is an ALLOWLIST — an unexpected/future kind (a device-code / service
    token added later, or an empty string) must NOT silently authenticate on ANY surface. A denylist
    (reject oauth_refresh/oauth_access, accept everything else) would fail OPEN at the /api chokepoint."""
    from sqlalchemy import select
    from stoa.auth.tokens import hash_token, identity_from_bearer, mint_token
    from stoa.models import ApiToken, Identity as IdentityRow
    me = IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True)
    db_session.add(me); db_session.flush()
    raw, _ = mint_token(db_session, me.id, name="future", scope="read"); db_session.flush()
    row = db_session.execute(
        select(ApiToken).where(ApiToken.token_hash == hash_token(raw))).scalars().first()
    row.kind = "future_kind"; db_session.flush()
    # rejected under BOTH the /api default AND the MCP opt-in — an unknown kind is never a credential.
    assert identity_from_bearer(db_session, raw) is None
    assert identity_from_bearer(db_session, raw, allow_oauth=True) is None


def test_plain_pat_resolves_by_default(db_session):
    from stoa.auth.tokens import identity_from_bearer, mint_token
    from stoa.models import Identity as IdentityRow
    me = IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True)
    db_session.add(me); db_session.flush()
    raw, _ = mint_token(db_session, me.id, name="cli", scope="read"); db_session.flush()
    ident = identity_from_bearer(db_session, raw)  # default allow_oauth=False
    assert ident is not None and ident.subject == "oidc|owner"


def test_rejected_oauth_access_does_not_stamp_last_used(db_session):
    """A token we reject for kind must NOT get its last_used_at stamped (mirrors StoaTokenVerifier)."""
    from sqlalchemy import select
    from stoa.auth.tokens import identity_from_bearer, hash_token
    from stoa.models import ApiToken
    _, pair = _mint_pair(db_session)
    row = db_session.execute(
        select(ApiToken).where(ApiToken.token_hash == hash_token(pair.access_token))).scalars().first()
    assert row is not None and row.last_used_at is None
    # Reject under the default → must not stamp (flush+refresh reads DB truth, not the in-memory row).
    assert identity_from_bearer(db_session, pair.access_token) is None
    db_session.flush(); db_session.refresh(row)
    assert row.last_used_at is None
    # Accept under opt-in → NOW it stamps.
    assert identity_from_bearer(db_session, pair.access_token, allow_oauth=True) is not None
    db_session.flush(); db_session.refresh(row)
    assert row.last_used_at is not None


# ---------------------------------------------------------------------------
# 2. Route-level: OAuth tokens rejected on /api, PATs still work (regression)
# ---------------------------------------------------------------------------

def _oidc(monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)


def _restore_none(monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_me_rejects_oauth_access_bearer(client_db, monkeypatch):
    _oidc(monkeypatch)
    s = client_db._stoa_session_factory()
    _, pair = _mint_pair(s); s.commit(); s.close()
    r = client_db.get("/auth/me", headers={"Authorization": f"Bearer {pair.access_token}"})
    assert r.status_code == 401
    _restore_none(monkeypatch)


def test_me_rejects_oauth_refresh_bearer(client_db, monkeypatch):
    _oidc(monkeypatch)
    s = client_db._stoa_session_factory()
    _, pair = _mint_pair(s); s.commit(); s.close()
    r = client_db.get("/auth/me", headers={"Authorization": f"Bearer {pair.refresh_token}"})
    assert r.status_code == 401
    _restore_none(monkeypatch)


def test_me_accepts_real_pat_bearer(client_db, monkeypatch):
    """Regression guard: hand-minted PATs must still authenticate the /api surface."""
    _oidc(monkeypatch)
    from stoa.auth.tokens import mint_token
    from stoa.models import Identity as IdentityRow
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True); s.add(me); s.flush()
    raw, _ = mint_token(s, me.id, name="cli", scope="read"); s.commit(); s.close()
    r = client_db.get("/auth/me", headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code == 200 and r.json()["subject"] == "oidc|owner"
    _restore_none(monkeypatch)


def test_settings_put_rejects_oauth_refresh_bearer(client_db, monkeypatch):
    """Instance-takeover path: a never-expiring refresh token must NOT reach PUT /settings."""
    _oidc(monkeypatch)
    s = client_db._stoa_session_factory()
    _, pair = _mint_pair(s); s.commit(); s.close()
    r = client_db.put("/settings", headers={"Authorization": f"Bearer {pair.refresh_token}"},
                      json={"llm_provider": "bedrock"})
    assert r.status_code == 401
    _restore_none(monkeypatch)


# ---------------------------------------------------------------------------
# 3. POST /auth/tokens amplification gate (Part C) — real bearer path
# ---------------------------------------------------------------------------

def test_read_pat_cannot_mint_write_token(client_db, monkeypatch):
    _oidc(monkeypatch)
    from stoa.auth.tokens import mint_token
    from stoa.models import Identity as IdentityRow
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True); s.add(me); s.flush()
    raw, _ = mint_token(s, me.id, name="ro", scope="read"); s.commit(); s.close()
    r = client_db.post("/auth/tokens", headers={"Authorization": f"Bearer {raw}"},
                       json={"name": "escalate", "scope": "write"})
    assert r.status_code == 403
    _restore_none(monkeypatch)


def test_read_pat_can_mint_read_token(client_db, monkeypatch):
    _oidc(monkeypatch)
    from stoa.auth.tokens import mint_token
    from stoa.models import Identity as IdentityRow
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True); s.add(me); s.flush()
    raw, _ = mint_token(s, me.id, name="ro", scope="read"); s.commit(); s.close()
    r = client_db.post("/auth/tokens", headers={"Authorization": f"Bearer {raw}"},
                       json={"name": "peer", "scope": "read"})
    assert r.status_code == 201
    _restore_none(monkeypatch)


def test_brain_scoped_pat_cannot_mint_unconfined_token(client_db, monkeypatch):
    _oidc(monkeypatch)
    from stoa.auth.tokens import mint_token
    from stoa.models import Identity as IdentityRow, Brain
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True); s.add(me); s.flush()
    brain = Brain(name="mine", owner_id=me.id); s.add(brain); s.flush()
    raw, _ = mint_token(s, me.id, name="scoped", scope="read", brain_scope=brain.id); s.commit(); s.close()
    r = client_db.post("/auth/tokens", headers={"Authorization": f"Bearer {raw}"},
                       json={"name": "unconfined", "scope": "read", "brain_scope": None})
    assert r.status_code == 403
    _restore_none(monkeypatch)


def test_expiring_pat_cannot_mint_nonexpiring_token(client_db, monkeypatch):
    _oidc(monkeypatch)
    from datetime import datetime, timedelta, timezone
    from stoa.auth.tokens import mint_token
    from stoa.models import Identity as IdentityRow
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True); s.add(me); s.flush()
    exp = datetime.now(timezone.utc) + timedelta(days=7)
    raw, _ = mint_token(s, me.id, name="temp", scope="read", expires_at=exp); s.commit(); s.close()
    r = client_db.post("/auth/tokens", headers={"Authorization": f"Bearer {raw}"},
                       json={"name": "forever", "scope": "read", "expires_in_days": None})
    assert r.status_code == 403
    _restore_none(monkeypatch)


def test_expiring_pat_cannot_mint_longer_lived_token(client_db, monkeypatch):
    """Fix B (temporal amplification): a 7-day PAT must not mint a token that OUTLIVES it (36500d) —
    the old gate only blocked non-expiring, so expiring→far-future slipped through unchecked."""
    _oidc(monkeypatch)
    from datetime import datetime, timedelta, timezone
    from stoa.auth.tokens import mint_token
    from stoa.models import Identity as IdentityRow
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True); s.add(me); s.flush()
    exp = datetime.now(timezone.utc) + timedelta(days=7)
    raw, _ = mint_token(s, me.id, name="temp", scope="read", expires_at=exp); s.commit(); s.close()
    r = client_db.post("/auth/tokens", headers={"Authorization": f"Bearer {raw}"},
                       json={"name": "longer", "scope": "read", "expires_in_days": 3650})
    assert r.status_code == 403
    _restore_none(monkeypatch)


def test_expiring_pat_can_mint_shorter_lived_token(client_db, monkeypatch):
    """Fix B: a shorter-lived child (1 day < the presenting 7-day token) is equal-or-weaker → allowed."""
    _oidc(monkeypatch)
    from datetime import datetime, timedelta, timezone
    from stoa.auth.tokens import mint_token
    from stoa.models import Identity as IdentityRow
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True); s.add(me); s.flush()
    exp = datetime.now(timezone.utc) + timedelta(days=7)
    raw, _ = mint_token(s, me.id, name="temp", scope="read", expires_at=exp); s.commit(); s.close()
    r = client_db.post("/auth/tokens", headers={"Authorization": f"Bearer {raw}"},
                       json={"name": "shorter", "scope": "read", "expires_in_days": 1})
    assert r.status_code == 201
    _restore_none(monkeypatch)


def test_write_pat_can_mint_read_token(client_db, monkeypatch):
    """Fix D (scope RANK): a write-presenting token minting a NARROWER read token is allowed —
    the rank check only blocks a child whose scope outranks the parent's."""
    _oidc(monkeypatch)
    from stoa.auth.tokens import mint_token
    from stoa.models import Identity as IdentityRow
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True); s.add(me); s.flush()
    raw, _ = mint_token(s, me.id, name="rw", scope="write"); s.commit(); s.close()
    r = client_db.post("/auth/tokens", headers={"Authorization": f"Bearer {raw}"},
                       json={"name": "narrower", "scope": "read"})
    assert r.status_code == 201
    _restore_none(monkeypatch)


def test_create_token_bad_brain_scope_uuid_422_not_500(client_db, monkeypatch):
    """Fix C (resiliency): a malformed brain_scope must be a clean 422 at the boundary, never a raw
    500 from _uuid.UUID(...) blowing up mid-handler."""
    _oidc(monkeypatch)
    from stoa.auth.deps import current_identity
    from stoa.auth.identity import Identity
    from stoa.models import Identity as IdentityRow
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True); s.add(me); s.commit(); s.close()
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|owner", email="o@x.io", is_owner=True, source="oidc")
    r = client_db.post("/auth/tokens", json={"name": "t", "scope": "read", "brain_scope": "not-a-uuid"})
    assert r.status_code == 422
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    _restore_none(monkeypatch)


def test_create_token_huge_expires_in_days_422_not_500(client_db, monkeypatch):
    """Fix C (resiliency): an enormous expires_in_days would OverflowError inside timedelta → 500.
    Bound it to a realistic 10y ceiling → clean 422."""
    _oidc(monkeypatch)
    from stoa.auth.deps import current_identity
    from stoa.auth.identity import Identity
    from stoa.models import Identity as IdentityRow
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True); s.add(me); s.commit(); s.close()
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|owner", email="o@x.io", is_owner=True, source="oidc")
    r = client_db.post("/auth/tokens", json={"name": "t", "scope": "read", "expires_in_days": 999999999})
    assert r.status_code == 422
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    _restore_none(monkeypatch)


def test_none_mode_amplification_gate_skipped(client_db):
    """Fix E: none-mode is 'no auth / unrestricted' by contract. A stale read PAT presented as a
    bearer in none-mode must NOT trigger the amplification gate (a false 403) — the whole gate is
    guarded behind auth_mode != none, so none-mode stays byte-identical. Mint the read PAT under the
    implicit-owner identity (who none-mode resolves as) so, absent the guard, token_for_request would
    find it and the read→write gate would wrongly 403 — the fix is what makes this 201."""
    from stoa.auth.identity import IMPLICIT_OWNER_SUBJECT
    from stoa.auth.tokens import mint_token
    from stoa.models import Identity as IdentityRow
    # auth_mode stays the default "none" — no _oidc(monkeypatch).
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject=IMPLICIT_OWNER_SUBJECT, email="", is_owner=True); s.add(me); s.flush()
    raw, _ = mint_token(s, me.id, name="ro", scope="read"); s.commit(); s.close()
    r = client_db.post("/auth/tokens", headers={"Authorization": f"Bearer {raw}"},
                       json={"name": "write", "scope": "write"})
    assert r.status_code == 201


def test_cookie_caller_unrestricted_by_amplification_gate(client_db, monkeypatch):
    """A session-cookie / override caller carries NO bearer → token_for_request None → gate skipped."""
    _oidc(monkeypatch)
    from stoa.auth.deps import current_identity
    from stoa.auth.identity import Identity
    from stoa.models import Identity as IdentityRow
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True); s.add(me); s.commit(); s.close()
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|owner", email="o@x.io", is_owner=True, source="oidc")
    r = client_db.post("/auth/tokens", json={"name": "write", "scope": "write"})
    assert r.status_code == 201
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    _restore_none(monkeypatch)
