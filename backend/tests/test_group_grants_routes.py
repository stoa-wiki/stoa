"""C3 — group-grant CRUD routes (owner-only, mirror individual grants) + all-surfaces reach.

Routes MIRROR the individual-grant routes: require_brain("write") + csrf_protect, 422 on bad role.
The all-surfaces proof: a bearer/PAT caller in a matching FRESH group reaches a group-shared brain
(the group union runs uniformly on the token surface, not just the web session).

EPHEMERAL FIXTURES ONLY (client_db → testcontainers pg17). Never touches real S3 / the demo.
"""
from datetime import datetime, timezone

from stoa.api import deps
from stoa.auth.deps import current_identity
from stoa.auth.identity import Identity as IdentityVO
from stoa.models import Brain, Identity as IdentityRow


def _oidc(monkeypatch):
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)


def _as(client_db, subject, email):
    """Route current_identity to this cookie-session caller (no bearer/cookie → CSRF is a no-op)."""
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: IdentityVO(
        subject=subject, email=email, source="oidc")


def _seed(client_db):
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject="oidc|owner", email="owner@x.io", is_owner=True)
    writer = IdentityRow(subject="oidc|writer", email="writer@x.io")
    stranger = IdentityRow(subject="oidc|stranger", email="stranger@x.io")
    s.add_all([owner, writer, stranger])
    s.flush()
    brain = Brain(name="shared", owner_id=owner.id)
    s.add(brain)
    s.flush()
    from stoa.repository_auth import add_grant
    add_grant(s, brain.id, writer.id, "write")
    s.commit()
    ids = {"brain": str(brain.id), "brain_id": brain.id}
    s.close()
    return ids


# ── CRUD (owner / write-grantee) ──────────────────────────────────────────────────────────────────

def test_owner_add_list_delete_group_grant(client_db, monkeypatch):
    _oidc(monkeypatch)
    ids = _seed(client_db)
    _as(client_db, "oidc|owner", "owner@x.io")
    r = client_db.post(f"/auth/brains/{ids['brain']}/group-grants",
                       json={"group_name": "partner-org", "role": "write"})
    assert r.status_code == 200, r.text
    r = client_db.get(f"/auth/brains/{ids['brain']}/group-grants")
    assert r.status_code == 200
    assert r.json() == [{"group_name": "partner-org", "role": "write"}]
    r = client_db.delete(f"/auth/brains/{ids['brain']}/group-grants/partner-org")
    assert r.status_code == 200
    assert client_db.get(f"/auth/brains/{ids['brain']}/group-grants").json() == []
    _restore(client_db, monkeypatch)


def test_bad_role_is_422(client_db, monkeypatch):
    _oidc(monkeypatch)
    ids = _seed(client_db)
    _as(client_db, "oidc|owner", "owner@x.io")
    r = client_db.post(f"/auth/brains/{ids['brain']}/group-grants",
                       json={"group_name": "partner-org", "role": "admin"})
    assert r.status_code == 422
    _restore(client_db, monkeypatch)


def test_write_grantee_cannot_mutate_group_grants_owner_only(client_db, monkeypatch):
    """Security decision: group-grant MUTATION (POST/DELETE) is OWNER-ONLY — a write-
    grantee is 403'd, because a group grant amplifies blast radius (re-sharing a brain to a whole IdP
    group, transitively, on the owner's keys). Listing (GET) stays write-grantee-visible (parity)."""
    _oidc(monkeypatch)
    ids = _seed(client_db)
    _as(client_db, "oidc|writer", "writer@x.io")
    # GET (listing) still allowed for a write-grantee — parity with individual grants.
    r = client_db.get(f"/auth/brains/{ids['brain']}/group-grants")
    assert r.status_code == 200, r.text
    # POST (add) is owner-only → a visible write-grantee is 403'd (require_brain_owner).
    r = client_db.post(f"/auth/brains/{ids['brain']}/group-grants",
                       json={"group_name": "partner-org", "role": "read"})
    assert r.status_code == 403, r.text
    # DELETE (remove) is owner-only too.
    r = client_db.delete(f"/auth/brains/{ids['brain']}/group-grants/partner-org")
    assert r.status_code == 403, r.text
    _restore(client_db, monkeypatch)


def test_group_write_grantee_cannot_mutate_group_grants(client_db, monkeypatch):
    """Teeth — the transitive-amplification case owner-only exists to stop: a caller whose write
    comes ONLY from a GROUP grant (not a direct grant, not ownership) is still 403'd on group-grant
    POST/DELETE. Proven meaningfully: the same caller CAN add an individual grant (require_brain('write'),
    so they demonstrably hold write) yet CANNOT add a group grant (require_brain_owner). is_brain_owner
    excludes them regardless of how write was obtained → no self-perpetuating re-share chain."""
    _oidc(monkeypatch)
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject="oidc|owner", email="owner@x.io", is_owner=True)
    gwriter = IdentityRow(subject="oidc|gwriter", email="gwriter@x.io")
    s.add_all([owner, gwriter])
    s.flush()
    brain = Brain(name="shared", owner_id=owner.id)
    s.add(brain)
    s.flush()
    from stoa.repository_auth import add_group_grant, set_identity_groups
    add_group_grant(s, brain.id, "eng", "write", None)  # brain shared WRITE with group 'eng'
    set_identity_groups(s, gwriter.id, ["eng"])          # gwriter's write is ONLY via the group
    s.commit()
    bid = str(brain.id)
    s.close()
    # Route gwriter as the caller carrying the fresh group claim (bypasses the freshness gate → fresh).
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: IdentityVO(
        subject="oidc|gwriter", email="gwriter@x.io", source="oidc", groups=("eng",))
    # Proof the caller HOLDS write: the individual-grant route (require_brain('write')) accepts them.
    r = client_db.post(f"/auth/brains/{bid}/grants", json={"email": "x@x.io", "role": "read"})
    assert r.status_code == 200, r.text
    # But GROUP-grant mutation is owner-only → 403 for the very same write-holding caller.
    r = client_db.post(f"/auth/brains/{bid}/group-grants",
                       json={"group_name": "everyone", "role": "write"})
    assert r.status_code == 403, r.text
    r = client_db.delete(f"/auth/brains/{bid}/group-grants/eng")
    assert r.status_code == 403, r.text
    _restore(client_db, monkeypatch)


def test_empty_group_name_is_422(client_db, monkeypatch):
    """An empty group_name is a clean 422 at the request boundary (min_length=1), never a 500."""
    _oidc(monkeypatch)
    ids = _seed(client_db)
    _as(client_db, "oidc|owner", "owner@x.io")
    r = client_db.post(f"/auth/brains/{ids['brain']}/group-grants",
                       json={"group_name": "", "role": "read"})
    assert r.status_code == 422, r.text
    _restore(client_db, monkeypatch)


def test_overlong_group_name_is_422(client_db, monkeypatch):
    """A group_name past the String(255) column width is a 422, not a raw 500 from
    StringDataRightTruncation on flush (mirrors the TokenIn.name max_length guard)."""
    _oidc(monkeypatch)
    ids = _seed(client_db)
    _as(client_db, "oidc|owner", "owner@x.io")
    r = client_db.post(f"/auth/brains/{ids['brain']}/group-grants",
                       json={"group_name": "x" * 300, "role": "read"})
    assert r.status_code == 422, r.text
    _restore(client_db, monkeypatch)


def test_stranger_cannot_reach_group_grants(client_db, monkeypatch):
    """A caller with no write access is 404'd by require_brain('write') (existence-hide)."""
    _oidc(monkeypatch)
    ids = _seed(client_db)
    _as(client_db, "oidc|stranger", "stranger@x.io")
    r = client_db.get(f"/auth/brains/{ids['brain']}/group-grants")
    assert r.status_code == 404
    r = client_db.post(f"/auth/brains/{ids['brain']}/group-grants",
                       json={"group_name": "partner-org", "role": "read"})
    assert r.status_code == 404
    _restore(client_db, monkeypatch)


# ── all-surfaces reach: a matching FRESH-group PAT caller reaches the group-shared brain ───────────

def test_bearer_caller_in_fresh_group_reaches_shared_brain(client_db, monkeypatch):
    _oidc(monkeypatch)
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject="oidc|owner", email="owner@x.io", is_owner=True)
    member = IdentityRow(subject="oidc|member", email="member@x.io")
    s.add_all([owner, member])
    s.flush()
    brain = Brain(name="partner-brain", owner_id=owner.id)
    s.add(brain)
    s.flush()
    from stoa.auth.tokens import mint_token
    from stoa.repository_auth import add_group_grant, set_identity_groups
    add_group_grant(s, brain.id, "partner-org", "read", None)
    set_identity_groups(s, member.id, ["partner-org"])  # fresh stamp = now()
    raw, _ = mint_token(s, member.id, name="cli", scope="read")
    s.commit()
    bid = str(brain.id)
    s.close()

    hdr = {"Authorization": f"Bearer {raw}"}
    # list: the group-shared brain shows up on the token surface
    r = client_db.get("/brains", headers=hdr)
    assert r.status_code == 200, r.text
    assert bid in {b["id"] for b in r.json()}
    # direct read: authorize_brain's group union admits the PAT caller
    r = client_db.get(f"/brains/{bid}", headers=hdr)
    assert r.status_code == 200, r.text
    _restore(client_db, monkeypatch)


def _restore(client_db, monkeypatch):
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
