def test_mint_list_revoke_token(client_db, monkeypatch):
    from stoa.api import deps
    from stoa.auth.deps import current_identity
    from stoa.auth.identity import Identity
    from stoa.models import Identity as IdentityRow
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); s.add(me); s.commit(); s.close()
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|me", email="me@x.io", source="oidc")
    # mint
    r = client_db.post("/auth/tokens", json={"name": "cli", "scope": "read"})
    assert r.status_code == 201
    raw = r.json()["token"]; assert raw.startswith("stoa_pat_")
    # list (never returns the raw token)
    lst = client_db.get("/auth/tokens").json()
    assert lst[0]["last4"] == raw[-4:] and "token" not in lst[0]
    tid = lst[0]["id"]
    # revoke
    assert client_db.delete(f"/auth/tokens/{tid}").status_code == 200
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_rename_token(client_db, monkeypatch):
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow
    from stoa.auth.deps import current_identity
    from stoa.auth.identity import Identity
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); s.add(me); s.commit(); s.close()
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|me", email="me@x.io", is_owner=True, source="oidc")
    tid = client_db.post("/auth/tokens", json={"name": "old", "scope": "read"}).json()["id"]
    r = client_db.patch(f"/auth/tokens/{tid}", json={"name": "renamed"})
    assert r.status_code == 200 and r.json()["name"] == "renamed"
    assert [t for t in client_db.get("/auth/tokens").json() if t["id"] == tid][0]["name"] == "renamed"
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_rename_token_not_yours_404(client_db, monkeypatch):
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow
    from stoa.auth.deps import current_identity
    from stoa.auth.identity import Identity
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); s.add(me)
    other = IdentityRow(subject="oidc|other", email="o@x.io", is_owner=False); s.add(other)
    s.commit(); s.close()
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|me", email="me@x.io", is_owner=True, source="oidc")
    tid = client_db.post("/auth/tokens", json={"name": "mine", "scope": "read"}).json()["id"]
    # switch to the OTHER identity → renaming my token must 404 (never reveal it exists)
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|other", email="o@x.io", is_owner=False, source="oidc")
    assert client_db.patch(f"/auth/tokens/{tid}", json={"name": "hijack"}).status_code == 404
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_revoke_token_bad_uuid_404(client_db, monkeypatch):
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow
    from stoa.auth.deps import current_identity
    from stoa.auth.identity import Identity
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); s.add(me); s.commit(); s.close()
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|me", email="me@x.io", is_owner=True, source="oidc")
    # a malformed token id must be a clean 404, not a 500 stack trace
    assert client_db.delete("/auth/tokens/not-a-uuid").status_code == 404
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_read_scoped_token_blocked_from_write_route(client_db, monkeypatch):
    # A read-scoped PAT cannot hit a write route even though its identity owns the brain.
    from stoa.api import deps
    from stoa.auth.identity import Identity
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.tokens import mint_token
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); s.add(me); s.commit()
    brain = Brain(name="mine", owner_id=me.id); s.add(brain); s.commit()
    raw, _ = mint_token(s, me.id, name="ro", scope="read"); s.commit()
    bid = str(brain.id); s.close()
    # Use the REAL bearer path (no current_identity override) so the token resolves the identity.
    r = client_db.post(f"/brains/{bid}/reembed", headers={"Authorization": f"Bearer {raw}"},
                       json={"embed_model_id": "x"})
    assert r.status_code == 403  # read token → forbidden on a write route
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
