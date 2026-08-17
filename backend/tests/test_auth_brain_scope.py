def test_brain_scoped_token_blocked_on_other_brain(client_db, monkeypatch):
    # A token minted scoped to brain A must NOT work on brain B, even though the identity owns both.
    from stoa.api import deps
    from stoa.auth.identity import Identity
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.tokens import mint_token
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); s.add(me); s.commit()
    brain_a = Brain(name="A", owner_id=me.id); brain_b = Brain(name="B", owner_id=me.id)
    s.add_all([brain_a, brain_b]); s.commit()
    raw, _ = mint_token(s, me.id, name="a-only", scope="read", brain_scope=brain_a.id); s.commit()
    a_id, b_id = str(brain_a.id), str(brain_b.id); s.close()
    hdr = {"Authorization": f"Bearer {raw}"}
    # scoped brain A → allowed (200); other brain B → 404 (scope confines it)
    assert client_db.get(f"/brains/{a_id}/pages", headers=hdr).status_code == 200
    assert client_db.get(f"/brains/{b_id}/pages", headers=hdr).status_code == 404
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_oauth_read_write_scope_satisfies_write_route(db_session):
    # L5: a PAT scope is only "read"/"write", but an OAuth token's scope is OAuth-style space-
    # separated ("read write"). A `!= "write"` compare wrongly DENIES write to a legitimately
    # write-granted OAuth client ("read write" != "write" is True). authorize_brain must match the
    # SET semantics used by the token exchange: write is satisfied when "write" is a member of the
    # space-separated scope. Driven via the MCP path (identity_and_request_for → request shim →
    # authorize_brain), which is how OAuth tokens actually reach authorize_brain.
    from fastapi import HTTPException
    from stoa.auth.deps import authorize_brain
    from stoa.mcp.auth import identity_and_request_for
    from stoa.oauth.tokens import issue_token_pair
    from stoa.models import Identity as IdentityRow, Brain, OAuthClient
    from stoa.config import Settings
    settings = Settings(auth_mode="oidc")
    me = IdentityRow(subject="oidc|rw", email="rw@x.io", is_owner=True); db_session.add(me)
    db_session.add(OAuthClient(client_id="cid", redirect_uris=["https://a/cb"])); db_session.flush()
    brain = Brain(name="research", owner_id=me.id); db_session.add(brain); db_session.flush()
    pair = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read write",
                            resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    ident, req = identity_and_request_for(settings, db_session, bearer=pair.access_token)
    # "read write" → write route ALLOWED (no raise). Today this 403s — watch it fail first.
    authorize_brain(db_session, req, ident, brain.id, "write")


def test_oauth_read_only_scope_denied_write_route(db_session):
    # L5 regression: a "read"-only OAuth token must STILL 403 a write route (fail-closed preserved).
    import pytest
    from fastapi import HTTPException
    from stoa.auth.deps import authorize_brain
    from stoa.mcp.auth import identity_and_request_for
    from stoa.oauth.tokens import issue_token_pair
    from stoa.models import Identity as IdentityRow, Brain, OAuthClient
    from stoa.config import Settings
    settings = Settings(auth_mode="oidc")
    me = IdentityRow(subject="oidc|ro", email="ro@x.io", is_owner=True); db_session.add(me)
    db_session.add(OAuthClient(client_id="cid", redirect_uris=["https://a/cb"])); db_session.flush()
    brain = Brain(name="research", owner_id=me.id); db_session.add(brain); db_session.flush()
    pair = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                            resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    ident, req = identity_and_request_for(settings, db_session, bearer=pair.access_token)
    with pytest.raises(HTTPException) as exc:
        authorize_brain(db_session, req, ident, brain.id, "write")
    assert exc.value.status_code == 403 and "read-only" in exc.value.detail


def test_unscoped_token_reaches_all_owned_brains(client_db, monkeypatch):
    # A token with NO brain_scope keeps working across the identity's brains (no regression).
    from stoa.api import deps
    from stoa.auth.identity import Identity
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.tokens import mint_token
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me2", email="me2@x.io", is_owner=True); s.add(me); s.commit()
    b1 = Brain(name="B1", owner_id=me.id); b2 = Brain(name="B2", owner_id=me.id)
    s.add_all([b1, b2]); s.commit()
    raw, _ = mint_token(s, me.id, name="all", scope="read", brain_scope=None); s.commit()
    id1, id2 = str(b1.id), str(b2.id); s.close()
    hdr = {"Authorization": f"Bearer {raw}"}
    assert client_db.get(f"/brains/{id1}/pages", headers=hdr).status_code == 200
    assert client_db.get(f"/brains/{id2}/pages", headers=hdr).status_code == 200
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_grants_list_brain_scoped_pat_confined(client_db, monkeypatch):
    # GET /auth/brains/{id}/grants goes through require_brain("write") → authorize_brain, which
    # enforces brain_scope. An A-scoped PAT must NOT read B's grant list (which would leak B's
    # collaborators / an existence oracle). Preserved from the red-team repro.
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.tokens import mint_token
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|gr", email="gr@x.io", is_owner=True); s.add(me); s.commit()
    a = Brain(name="A", owner_id=me.id); b = Brain(name="B", owner_id=me.id)
    s.add_all([a, b]); s.commit()
    raw, _ = mint_token(s, me.id, name="a-only", scope="write", brain_scope=a.id); s.commit()
    b_id = str(b.id); s.close()
    hdr = {"Authorization": f"Bearer {raw}"}
    rb = client_db.get(f"/auth/brains/{b_id}/grants", headers=hdr)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert rb.status_code in (403, 404), (
        f"A-scoped PAT read sibling B's grants: {rb.status_code} {rb.text!r}")


def test_dangling_brain_scope_fails_closed(client_db, monkeypatch):
    # A token scoped to a since-DELETED brain must fail CLOSED (see none), never OPEN (see all).
    # list is confined to {dangling} ∩ {A,B} = {} → []; asking a real owned brain → 404. Preserved
    # from the red-team repro.
    import uuid
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.tokens import mint_token
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|dg", email="dg@x.io", is_owner=True); s.add(me); s.commit()
    a = Brain(name="A", owner_id=me.id); b = Brain(name="B", owner_id=me.id)
    s.add_all([a, b]); s.commit()
    dangling = uuid.uuid4()  # a brain id that does not exist
    raw, _ = mint_token(s, me.id, name="tok", scope="read", brain_scope=dangling); s.commit()
    a_id = str(a.id); s.close()
    hdr = {"Authorization": f"Bearer {raw}"}
    rl = client_db.get("/brains", headers=hdr)
    ra = client_db.post(f"/brains/{a_id}/ask", json={"question": "hi"}, headers=hdr)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert rl.status_code == 200 and rl.json() == [], (
        f"dangling-scope token fails OPEN on list: {rl.status_code} {rl.text!r}")
    assert ra.status_code == 404, f"dangling-scope ask should 404; got {ra.status_code}"
