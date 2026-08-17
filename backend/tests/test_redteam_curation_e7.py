"""RED-TEAM — re-verify the Phase-1 maintenance owner-gate STILL holds after the maintenance-history
route/schema additions, extended to the NEW GET /brains/{id}/maintenance/history read.

The maintenance-history read endpoint exposes a brain's maintenance activity (what was checked/pruned,
when). That is brain-private data behind the SAME owner/curation gate as POST /maintenance — a
read-grantee, a write-grantee without curation_shared, a cross-owner token, and an out-of-scope
brain-scoped PAT must all fail closed EXACTLY as they do for lint/prune. If they didn't, the history
read would be a side-channel leak around the gate the 13-attack red-team locked.

Mirrors test_redteam_curation.py's real-token/real-request idiom against testcontainers pg17.
"""
from __future__ import annotations

import uuid


def _mk_identity(client_db, subject, *, is_owner=False):
    from stoa.models import Identity as IdentityRow
    s = client_db._stoa_session_factory()
    who = IdentityRow(subject=subject, email=f"{subject}@x.io", is_owner=is_owner)
    s.add(who); s.commit()
    ident_id = who.id
    s.close()
    return ident_id


def _mk_brain(client_db, *, owner_id, curation_shared=False, name="research"):
    from stoa.models import Brain
    s = client_db._stoa_session_factory()
    b = Brain(name=name, owner_id=owner_id, curation_shared=curation_shared)
    s.add(b); s.commit()
    bid = str(b.id)
    s.close()
    return bid


def _grant(client_db, brain_id, identity_id, role):
    from stoa.repository_auth import add_grant
    s = client_db._stoa_session_factory()
    add_grant(s, uuid.UUID(brain_id), identity_id, role); s.commit()
    s.close()


def _token(client_db, identity_id, *, scope, brain_scope=None):
    from stoa.auth.tokens import mint_token
    s = client_db._stoa_session_factory()
    raw, _ = mint_token(s, identity_id, name="tok", scope=scope, brain_scope=brain_scope); s.commit()
    s.close()
    return raw


def _oidc(monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)


def _none(monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


# ==================================================================== history: owner OK
def test_history_owner_ok(client_db, monkeypatch):
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|e7h-own1", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner)
    hdr = {"Authorization": f"Bearer {_token(client_db, owner, scope='write')}"}
    r = client_db.get(f"/brains/{bid}/maintenance/history", headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 200, f"owner denied history: {r.status_code} {r.text!r}"


# ==================================================================== history: read-grantee 403
def test_history_read_grantee_403(client_db, monkeypatch):
    """A READ-grantee (even with a write-scoped PAT + curation_shared ON) must 403 on history —
    identical to lint/prune: maintenance is a write action, history is its private record."""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|e7h-own2", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=True)
    reader = _mk_identity(client_db, "oidc|e7h-reader2")
    _grant(client_db, bid, reader, "read")
    hdr = {"Authorization": f"Bearer {_token(client_db, reader, scope='write')}"}
    r = client_db.get(f"/brains/{bid}/maintenance/history", headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 403, f"read-grantee read history: {r.status_code} {r.text!r}"


# ==================================================================== history: write-grantee gated on flag
def test_history_write_grantee_gated_on_flag(client_db, monkeypatch):
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|e7h-own3", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=False)
    writer = _mk_identity(client_db, "oidc|e7h-writer3")
    _grant(client_db, bid, writer, "write")
    hdr = {"Authorization": f"Bearer {_token(client_db, writer, scope='write')}"}
    r_off = client_db.get(f"/brains/{bid}/maintenance/history", headers=hdr)
    # owner shares curation → the write-grantee may now read history too
    ohdr = {"Authorization": f"Bearer {_token(client_db, owner, scope='write')}"}
    client_db.post(f"/brains/{bid}/curation-shared", json={"enabled": True}, headers=ohdr)
    r_on = client_db.get(f"/brains/{bid}/maintenance/history", headers=hdr)
    _none(monkeypatch)
    assert r_off.status_code == 403, f"write-grantee read history w/ flag off: {r_off.text!r}"
    assert r_on.status_code == 200, f"write-grantee denied history after share: {r_on.text!r}"


# ==================================================================== history: cross-owner 404
def test_history_cross_owner_token_404(client_db, monkeypatch):
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|e7h-own4", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=True)
    stranger = _mk_identity(client_db, "oidc|e7h-stranger4")  # no grant
    hdr = {"Authorization": f"Bearer {_token(client_db, stranger, scope='write')}"}
    r = client_db.get(f"/brains/{bid}/maintenance/history", headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 404, f"stranger read history: {r.status_code} {r.text!r}"


# ==================================================================== history: out-of-scope PAT 404
def test_history_brainscoped_pat_wrong_brain_404(client_db, monkeypatch):
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|e7h-own5", is_owner=True)
    x = _mk_brain(client_db, owner_id=owner, curation_shared=True, name="X")
    y = _mk_brain(client_db, owner_id=owner, curation_shared=True, name="Y")
    writer = _mk_identity(client_db, "oidc|e7h-writer5")
    _grant(client_db, x, writer, "write")
    _grant(client_db, y, writer, "write")
    hdr = {"Authorization": f"Bearer {_token(client_db, writer, scope='write', brain_scope=uuid.UUID(y))}"}
    r = client_db.get(f"/brains/{x}/maintenance/history", headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 404, f"Y-scoped PAT read X's history: {r.status_code} {r.text!r}"


# ==================================================================== history: cross-brain data isolation
def test_history_does_not_leak_other_brains_rows(client_db, monkeypatch):
    """A brain's history returns ONLY that brain's MaintenanceJob rows — never a sibling's, even one
    owned by the same owner. (The row query must filter on brain_id.)"""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|e7h-own6", is_owner=True)
    x = _mk_brain(client_db, owner_id=owner, name="X")
    y = _mk_brain(client_db, owner_id=owner, name="Y")
    ohdr = {"Authorization": f"Bearer {_token(client_db, owner, scope='write')}"}
    # run maintenance on Y only
    client_db.post(f"/brains/{y}/maintenance", json={"kind": "lint"}, headers=ohdr)
    client_db.post(f"/brains/{y}/maintenance", json={"kind": "lint"}, headers=ohdr)
    rx = client_db.get(f"/brains/{x}/maintenance/history", headers=ohdr)
    ry = client_db.get(f"/brains/{y}/maintenance/history", headers=ohdr)
    _none(monkeypatch)
    assert rx.status_code == 200 and rx.json() == [], f"X's history leaked Y's rows: {rx.text!r}"
    assert ry.status_code == 200 and len(ry.json()) == 2
