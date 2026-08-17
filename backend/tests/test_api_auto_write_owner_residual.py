"""The per-brain OWNER check on the owner-only setters (set_auto_write /
set_curation_shared).

Both setters already route through require_owner + authorize_brain(...,"write"), which closes
the NO-GRANT cross-owner case (404) + confines a brain-scoped/read-only PAT. The RESIDUAL gap this file
pins: once pooled multi-tenant roles exist, an instance-owner (is_owner=True) who ALSO holds a WRITE
GRANT on ANOTHER owner's brain would pass BOTH layers (require_owner: True; authorize_brain: has a write
grant → role satisfied) and could flip the review gate (auto_write / curation_shared) on a brain they do
NOT own. Weakening another owner's review gate is a cross-owner escalation.

The fix (additive, byte-identical single-user): a per-brain OWNER check AFTER authorize_brain — the caller
must actually OWN this brain (not merely hold a write grant) to flip the owner-only posture. A write-
grantee is 403'd. The brain's TRUE owner still succeeds; none-mode's implicit owner (owns the NULL-owner
brains) is unaffected.

These drive the REAL token path (mint_token + Bearer) so the live-token identity is exercised.
"""
from __future__ import annotations

import uuid


def _two_owners_grant_write(client_db, *, brain_owner_subject, grantee_subject, grantee_is_owner):
    """Owner A owns brain X; grantee B holds a WRITE grant on X. B has an UNSCOPED write PAT. Returns
    (brain_id, raw_token_for_B)."""
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.repository_auth import add_grant
    from stoa.auth.tokens import mint_token
    s = client_db._stoa_session_factory()
    a = IdentityRow(subject=brain_owner_subject, email=f"{brain_owner_subject}@x.io", is_owner=False)
    # The grantee is the INSTANCE owner (is_owner=True) in the escalation case — proves require_owner
    # passes yet the per-brain owner check still fences them.
    b = IdentityRow(subject=grantee_subject, email=f"{grantee_subject}@x.io", is_owner=grantee_is_owner)
    s.add_all([a, b]); s.commit()
    brain = Brain(name="X", owner_id=a.id); s.add(brain); s.commit()
    add_grant(s, brain.id, b.id, "write"); s.commit()
    raw, _ = mint_token(s, b.id, name="tok", scope="write", brain_scope=None); s.commit()
    bid = str(brain.id); s.close()
    return bid, raw


def _auto_write_in_db(client_db, brain_id):
    from stoa.models import Brain
    s = client_db._stoa_session_factory()
    try:
        return s.get(Brain, uuid.UUID(brain_id)).auto_write
    finally:
        s.close()


def _curation_shared_in_db(client_db, brain_id):
    from stoa.models import Brain
    s = client_db._stoa_session_factory()
    try:
        return s.get(Brain, uuid.UUID(brain_id)).curation_shared
    finally:
        s.close()


def test_write_grantee_instance_owner_cannot_flip_auto_write_on_anothers_brain(client_db, monkeypatch):
    # The escalation case: B is the INSTANCE owner (require_owner passes) AND holds a WRITE grant on A's
    # brain X (authorize_brain('write') passes). B must STILL be 403'd from flipping X's review gate — B
    # does not OWN X. The flag must be UNCHANGED in the DB.
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    bid, raw = _two_owners_grant_write(
        client_db, brain_owner_subject="oidc|res-ownerA", grantee_subject="oidc|res-instowner",
        grantee_is_owner=True)
    hdr = {"Authorization": f"Bearer {raw}"}
    before = _auto_write_in_db(client_db, bid)
    r = client_db.post(f"/brains/{bid}/auto-write", json={"enabled": True}, headers=hdr)
    after = _auto_write_in_db(client_db, bid)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert r.status_code == 403, f"write-grantee instance-owner flipped ANOTHER owner's gate: {r.status_code} {r.text!r}"
    assert before is False and after is False, "X.auto_write must be UNCHANGED (cross-owner grantee denied)"


def test_write_grantee_instance_owner_cannot_flip_curation_shared_on_anothers_brain(client_db, monkeypatch):
    # Same escalation, the curation_shared setter (identical owner-only posture).
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    bid, raw = _two_owners_grant_write(
        client_db, brain_owner_subject="oidc|res-ownerB", grantee_subject="oidc|res-instowner2",
        grantee_is_owner=True)
    hdr = {"Authorization": f"Bearer {raw}"}
    before = _curation_shared_in_db(client_db, bid)
    r = client_db.post(f"/brains/{bid}/curation-shared", json={"enabled": True}, headers=hdr)
    after = _curation_shared_in_db(client_db, bid)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert r.status_code == 403, f"write-grantee flipped ANOTHER owner's curation gate: {r.status_code} {r.text!r}"
    assert before is False and after is False, "X.curation_shared must be UNCHANGED (cross-owner grantee denied)"


def test_true_owner_still_flips_auto_write(client_db, monkeypatch):
    # Regression: the brain's TRUE owner (is_owner=True as today's single-owner OSS instance) flips its
    # OWN brain's auto_write → 200 and the flag actually changes. The per-brain owner check must not
    # regress the legitimate owner path.
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.tokens import mint_token
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject="oidc|res-trueowner", email="t@x.io", is_owner=True); s.add(owner); s.commit()
    brain = Brain(name="own", owner_id=owner.id); s.add(brain); s.commit()
    raw, _ = mint_token(s, owner.id, name="tok", scope="write", brain_scope=None); s.commit()
    bid = str(brain.id); s.close()
    hdr = {"Authorization": f"Bearer {raw}"}
    r = client_db.post(f"/brains/{bid}/auto-write", json={"enabled": True}, headers=hdr)
    after = _auto_write_in_db(client_db, bid)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert r.status_code == 200 and r.json() == {"auto_write": True}
    assert after is True, "the brain's true owner must still flip its own auto_write"


def test_none_mode_implicit_owner_flips_auto_write_unchanged(client_db):
    # none-mode (default): the implicit owner owns the NULL-owner brains, so the per-brain owner check is
    # byte-identical — creating a brain + flipping auto_write works exactly as before (no auth wall).
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    r = client_db.post(f"/brains/{bid}/auto-write", json={"enabled": True})
    assert r.status_code == 200 and r.json() == {"auto_write": True}
    assert _auto_write_in_db(client_db, bid) is True
