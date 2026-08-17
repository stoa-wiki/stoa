def test_owner_can_toggle_auto_write(client_db, monkeypatch):
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.identity import Identity
    from stoa.auth.deps import current_identity
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True); s.add(me); s.commit()
    b = Brain(name="research", owner_id=me.id); s.add(b); s.commit()
    bid = str(b.id); s.close()

    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|owner", email="o@x.io", is_owner=True, source="oidc")
    r = client_db.post(f"/brains/{bid}/auto-write", json={"enabled": True})
    assert r.status_code == 200 and r.json()["auto_write"] is True
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_non_owner_cannot_toggle(client_db, monkeypatch):
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.identity import Identity
    from stoa.auth.deps import current_identity
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject="oidc|owner2", email="o2@x.io", is_owner=True); s.add(owner); s.commit()
    b = Brain(name="research", owner_id=owner.id); s.add(b); s.commit()
    bid = str(b.id); s.close()
    # a NON-owner identity
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|rando", email="r@x.io", is_owner=False, source="oidc")
    r = client_db.post(f"/brains/{bid}/auto-write", json={"enabled": True})
    assert r.status_code == 403
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_auto_write_bad_uuid_404(client_db, monkeypatch):
    from stoa.api import deps
    from stoa.auth.identity import Identity
    from stoa.auth.deps import current_identity
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|owner", email="o@x.io", is_owner=True, source="oidc")
    r = client_db.post("/brains/not-a-uuid/auto-write", json={"enabled": True})
    assert r.status_code == 404
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_auto_write_missing_brain_404(client_db, monkeypatch):
    import uuid
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow
    from stoa.auth.identity import Identity
    from stoa.auth.deps import current_identity
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    # Persist the owner row: the route now runs through authorize_brain, which resolves owner_id from
    # the identity's subject (an unpersisted identity fail-closes 401). A persisted owner hitting a
    # nonexistent brain gets 404 from grant_role (session.get(Brain) → None) — the intent of this test.
    s = client_db._stoa_session_factory()
    s.add(IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True)); s.commit(); s.close()
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|owner", email="o@x.io", is_owner=True, source="oidc")
    r = client_db.post(f"/brains/{uuid.uuid4()}/auto-write", json={"enabled": True})
    assert r.status_code == 404
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


# ---------------------------------------------------------------- SECURITY (red-team HIGH)
# set_auto_write flips a brain's MCP review gate (review→auto). It was gated ONLY by require_owner
# (the instance-owner flag) + a bare session.get(Brain), so it NEVER confined a brain-scoped PAT,
# NEVER rejected a read-only token, and NEVER checked the caller held write on THAT brain (an owner
# could flip auto_write on ANOTHER user's brain). The fix routes it through authorize_brain(...,
# "write") — the same chokepoint put_brain_models / rebuild use. These drive the REAL token path
# (mint_token + Bearer) so the live-token confinement is actually exercised (a current_identity
# dependency-override carries no token → brain_scope would be None → the fix untested).
def _owner_with_two_brains(client_db, *, subject, email, scope="read", scope_to_a=True):
    """Mint an owner with brains A + B and a PAT (default: A-scoped, read). Returns (raw, a_id, b_id)."""
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.tokens import mint_token
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject=subject, email=email, is_owner=True)
    s.add(me); s.commit()
    a = Brain(name="A", owner_id=me.id); b = Brain(name="B", owner_id=me.id)
    s.add_all([a, b]); s.commit()
    raw, _ = mint_token(s, me.id, name="tok", scope=scope,
                        brain_scope=(a.id if scope_to_a else None))
    s.commit()
    a_id, b_id = str(a.id), str(b.id)
    s.close()
    return raw, a_id, b_id


def _auto_write_in_db(client_db, brain_id):
    from stoa.models import Brain
    s = client_db._stoa_session_factory()
    try:
        return s.get(Brain, __import__("uuid").UUID(brain_id)).auto_write
    finally:
        s.close()


def test_auto_write_brain_scoped_pat_cannot_touch_other_brain(client_db, monkeypatch):
    # A brain-scoped PAT (scoped to A) POSTing auto-write on sibling B → 404 (scope confines it,
    # 404-not-403 so it can't even confirm B exists), and B.auto_write must be UNCHANGED in the DB.
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    raw, a_id, b_id = _owner_with_two_brains(
        client_db, subject="oidc|s184a", email="s184a@x.io", scope="read", scope_to_a=True)
    hdr = {"Authorization": f"Bearer {raw}"}
    before = _auto_write_in_db(client_db, b_id)
    rb = client_db.post(f"/brains/{b_id}/auto-write", json={"enabled": True}, headers=hdr)
    after = _auto_write_in_db(client_db, b_id)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert rb.status_code == 404, f"brain-scoped PAT reached sibling B: {rb.status_code} {rb.text!r}"
    assert before is False and after is False, "B.auto_write must be UNCHANGED by the confined token"


def test_auto_write_read_scoped_pat_cannot_write(client_db, monkeypatch):
    # An UNSCOPED read-only PAT POSTing auto-write on its OWN brain A → 403 (write scope required):
    # even though the identity owns A, a read-only capability can never satisfy this write route.
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    raw, a_id, b_id = _owner_with_two_brains(
        client_db, subject="oidc|s184b", email="s184b@x.io", scope="read", scope_to_a=False)
    hdr = {"Authorization": f"Bearer {raw}"}
    before = _auto_write_in_db(client_db, a_id)
    ra = client_db.post(f"/brains/{a_id}/auto-write", json={"enabled": True}, headers=hdr)
    after = _auto_write_in_db(client_db, a_id)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert ra.status_code == 403, f"read-only PAT performed a write: {ra.status_code} {ra.text!r}"
    assert before is False and after is False, "A.auto_write must be UNCHANGED by a read-only token"


def test_auto_write_cross_owner_denied(client_db, monkeypatch):
    # The instance owner's UNSCOPED WRITE PAT POSTing auto-write on brain C owned by a DIFFERENT
    # identity → 404 (no grant on C). require_owner alone (is_owner flag) let the owner reach any
    # brain; authorize_brain requires an actual grant/ownership role on THIS brain.
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.tokens import mint_token
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject="oidc|s184c-own", email="own@x.io", is_owner=True)
    other = IdentityRow(subject="oidc|s184c-oth", email="oth@x.io", is_owner=False)
    s.add_all([owner, other]); s.commit()
    c = Brain(name="C", owner_id=other.id); s.add(c); s.commit()  # owned by the OTHER user
    raw, _ = mint_token(s, owner.id, name="tok", scope="write", brain_scope=None); s.commit()
    c_id = str(c.id); s.close()
    hdr = {"Authorization": f"Bearer {raw}"}
    before = _auto_write_in_db(client_db, c_id)
    rc = client_db.post(f"/brains/{c_id}/auto-write", json={"enabled": True}, headers=hdr)
    after = _auto_write_in_db(client_db, c_id)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert rc.status_code == 404, f"owner flipped ANOTHER user's brain: {rc.status_code} {rc.text!r}"
    assert before is False and after is False, "C.auto_write must be UNCHANGED (cross-owner denied)"


def test_auto_write_owner_on_own_brain_succeeds(client_db, monkeypatch):
    # Regression: the legitimate path still works — the owner's UNSCOPED WRITE PAT flips auto_write
    # on a brain it OWNS → 200 and the flag actually changes in the DB.
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    raw, a_id, b_id = _owner_with_two_brains(
        client_db, subject="oidc|s184d", email="s184d@x.io", scope="write", scope_to_a=False)
    hdr = {"Authorization": f"Bearer {raw}"}
    ra = client_db.post(f"/brains/{a_id}/auto-write", json={"enabled": True}, headers=hdr)
    after = _auto_write_in_db(client_db, a_id)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert ra.status_code == 200 and ra.json() == {"auto_write": True}
    assert after is True, "owner's own-brain write must actually flip auto_write"
