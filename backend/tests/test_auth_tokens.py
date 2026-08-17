from stoa.auth.tokens import mint_token, hash_token, identity_from_bearer
from stoa.models import Identity, ApiToken


def test_mint_returns_prefixed_token_and_row(db_session):
    ident = Identity(subject="oidc|me", email="me@x.io"); db_session.add(ident); db_session.flush()
    raw, row = mint_token(db_session, ident.id, name="cli", scope="read")
    db_session.flush()
    assert raw.startswith("stoa_pat_")
    assert row.token_hash == hash_token(raw)          # only the hash is stored
    assert row.last4 == raw[-4:] and row.scope == "read"


def test_identity_from_bearer_resolves_and_rejects(db_session):
    ident = Identity(subject="oidc|me", email="me@x.io"); db_session.add(ident); db_session.flush()
    raw, _ = mint_token(db_session, ident.id, name="cli", scope="write"); db_session.flush()
    got = identity_from_bearer(db_session, raw)
    assert got is not None and got.subject == "oidc|me" and got.source == "token"
    assert identity_from_bearer(db_session, "stoa_pat_bogus") is None


def test_revoked_token_rejected(db_session):
    import datetime
    ident = Identity(subject="oidc|me", email="me@x.io"); db_session.add(ident); db_session.flush()
    raw, row = mint_token(db_session, ident.id, name="cli", scope="read"); db_session.flush()
    row.revoked_at = datetime.datetime.now(datetime.timezone.utc); db_session.flush()
    assert identity_from_bearer(db_session, raw) is None


def test_expired_token_rejected(db_session):
    # A token minted with a PAST expires_at is rejected by identity_from_bearer (the expiry branch
    # is now LIVE — expires_at is settable at mint, not a dead branch). Proves time-bounding works.
    import datetime
    past = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
    ident = Identity(subject="oidc|me", email="me@x.io"); db_session.add(ident); db_session.flush()
    raw, _ = mint_token(db_session, ident.id, name="cli", scope="read", expires_at=past)
    db_session.flush()
    assert identity_from_bearer(db_session, raw) is None


def test_unexpired_token_still_resolves(db_session):
    # A token with a FUTURE expires_at still resolves — the expiry check is <, not a blanket reject
    # whenever expires_at is set.
    import datetime
    future = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=30)
    ident = Identity(subject="oidc|me", email="me@x.io"); db_session.add(ident); db_session.flush()
    raw, _ = mint_token(db_session, ident.id, name="cli", scope="read", expires_at=future)
    db_session.flush()
    got = identity_from_bearer(db_session, raw)
    assert got is not None and got.subject == "oidc|me"


def test_create_token_route_sets_future_expiry(client_db, monkeypatch):
    # Route-level: minting with expires_in_days=30 returns 201 and persists a FUTURE expires_at on
    # the row (the mint→row expiry plumbing is wired end-to-end, not just the model column).
    import datetime
    from stoa.api import deps
    from stoa.auth.deps import current_identity
    from stoa.auth.identity import Identity as IdentityVO
    from stoa.models import Identity as IdentityRow, ApiToken
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); s.add(me); s.commit(); s.close()
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: IdentityVO(
        subject="oidc|me", email="me@x.io", source="oidc")
    r = client_db.post("/auth/tokens", json={"name": "cli", "scope": "read", "expires_in_days": 30})
    assert r.status_code == 201
    tid = r.json()["id"]
    s = client_db._stoa_session_factory()
    row = s.get(ApiToken, __import__("uuid").UUID(tid))
    assert row.expires_at is not None and row.expires_at > datetime.datetime.now(datetime.timezone.utc)
    s.close()
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
