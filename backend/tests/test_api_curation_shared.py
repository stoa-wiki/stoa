"""The SAFE on-demand maintenance review API.

Two changes under test:
  1. curation_shared posture flag (default false = OWNER-ONLY maintenance) + its owner-only setter,
     mirroring auto_write EXACTLY.
  2. authorize_curation — the access gate on BOTH lint and prune (maintenance = an owner action):
       owner always; a WRITE-grantee only when brain.curation_shared; a READ-grantee never (403);
       out-of-scope / cross-owner / nonexistent → 404 (authorize_brain's fail-closed semantics).
  3. per-finding go/no-go prune — a human approves/skips EACH finding (approved set), apply_all
     stays as a back-compat "select all" and now defaults false.

The gate tests drive the REAL token path (mint_token + Bearer) so live-token confinement is actually
exercised (mirrors test_api_brain_auto_write's security suite). auth_mode is flipped to oidc for the
duration and restored to none.
"""
from __future__ import annotations

import uuid


# ---------------------------------------------------------------- helpers
def _seed_owner_and_brain(client_db, *, owner_subject, curation_shared=False):
    """One owner identity + one brain it owns (curation_shared as given). Returns (owner_id, brain_id)."""
    from stoa.models import Identity as IdentityRow, Brain
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject=owner_subject, email=f"{owner_subject}@x.io", is_owner=True)
    s.add(owner); s.commit()
    b = Brain(name="research", owner_id=owner.id, curation_shared=curation_shared)
    s.add(b); s.commit()
    owner_id, bid = owner.id, str(b.id)
    s.close()
    return owner_id, bid


def _grant_and_token(client_db, brain_id, *, subject, role, scope):
    """A second identity with a `role` grant on brain_id + a PAT at `scope`. Returns the raw token."""
    from stoa.models import Identity as IdentityRow
    from stoa.repository_auth import add_grant
    from stoa.auth.tokens import mint_token
    s = client_db._stoa_session_factory()
    who = IdentityRow(subject=subject, email=f"{subject}@x.io", is_owner=False)
    s.add(who); s.commit()
    add_grant(s, uuid.UUID(brain_id), who.id, role); s.commit()
    raw, _ = mint_token(s, who.id, name="tok", scope=scope, brain_scope=None); s.commit()
    s.close()
    return raw


def _owner_token(client_db, owner_id, *, scope="write", brain_scope=None):
    from stoa.auth.tokens import mint_token
    s = client_db._stoa_session_factory()
    raw, _ = mint_token(s, owner_id, name="tok", scope=scope, brain_scope=brain_scope); s.commit()
    s.close()
    return raw


def _curation_shared_in_db(client_db, brain_id):
    from stoa.models import Brain
    s = client_db._stoa_session_factory()
    try:
        return s.get(Brain, uuid.UUID(brain_id)).curation_shared
    finally:
        s.close()


# ---------------------------------------------------------------- (1) access gate: owner
def test_owner_can_lint_and_prune(client_db, monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    owner_id, bid = _seed_owner_and_brain(client_db, owner_subject="oidc|c-own1")
    hdr = {"Authorization": f"Bearer {_owner_token(client_db, owner_id)}"}
    rl = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"}, headers=hdr)
    rp = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "prune"}, headers=hdr)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert rl.status_code == 200 and rl.json()["kind"] == "lint"
    assert rp.status_code == 200 and rp.json()["kind"] == "prune"


# ---------------------------------------------------------------- (1) read-grantee always 403
def test_read_grantee_forbidden_on_lint_and_prune(client_db, monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    # even with curation_shared TRUE, a READ-grantee may never run maintenance (it's a write action)
    _, bid = _seed_owner_and_brain(client_db, owner_subject="oidc|c-own2", curation_shared=True)
    raw = _grant_and_token(client_db, bid, subject="oidc|c-reader", role="read", scope="read")
    hdr = {"Authorization": f"Bearer {raw}"}
    rl = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"}, headers=hdr)
    rp = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "prune"}, headers=hdr)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert rl.status_code == 403, f"read-grantee ran lint: {rl.status_code} {rl.text!r}"
    assert rp.status_code == 403, f"read-grantee ran prune: {rp.status_code} {rp.text!r}"


# ---------------------------------------------------------------- (1) write-grantee gated on the flag
def test_write_grantee_forbidden_when_curation_not_shared(client_db, monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    _, bid = _seed_owner_and_brain(client_db, owner_subject="oidc|c-own3", curation_shared=False)
    raw = _grant_and_token(client_db, bid, subject="oidc|c-writer3", role="write", scope="write")
    hdr = {"Authorization": f"Bearer {raw}"}
    rl = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"}, headers=hdr)
    rp = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "prune"}, headers=hdr)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert rl.status_code == 403, f"write-grantee ran lint w/ flag off: {rl.status_code} {rl.text!r}"
    assert rp.status_code == 403, f"write-grantee ran prune w/ flag off: {rp.status_code} {rp.text!r}"


def test_write_grantee_allowed_when_curation_shared(client_db, monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    _, bid = _seed_owner_and_brain(client_db, owner_subject="oidc|c-own4", curation_shared=True)
    raw = _grant_and_token(client_db, bid, subject="oidc|c-writer4", role="write", scope="write")
    hdr = {"Authorization": f"Bearer {raw}"}
    rl = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"}, headers=hdr)
    rp = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "prune"}, headers=hdr)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert rl.status_code == 200 and rl.json()["kind"] == "lint"
    assert rp.status_code == 200 and rp.json()["kind"] == "prune"


# ---------------------------------------------------------------- (1) cross-owner / out-of-scope → 404
def test_cross_owner_token_404(client_db, monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    # brain owned by owner4b (shared on), a DIFFERENT identity's unscoped write PAT with NO grant → 404
    from stoa.models import Identity as IdentityRow
    from stoa.auth.tokens import mint_token
    _, bid = _seed_owner_and_brain(client_db, owner_subject="oidc|c-own5", curation_shared=True)
    s = client_db._stoa_session_factory()
    stranger = IdentityRow(subject="oidc|c-stranger", email="stranger@x.io", is_owner=False)
    s.add(stranger); s.commit()
    raw, _ = mint_token(s, stranger.id, name="tok", scope="write", brain_scope=None); s.commit()
    s.close()
    hdr = {"Authorization": f"Bearer {raw}"}
    rl = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"}, headers=hdr)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert rl.status_code == 404, f"stranger reached the brain: {rl.status_code} {rl.text!r}"


def test_brain_scoped_pat_cannot_touch_other_brain_maintenance(client_db, monkeypatch):
    # An owner PAT scoped to brain A POSTing maintenance on sibling B → 404 (scope confines it).
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    owner_id, a_id = _seed_owner_and_brain(client_db, owner_subject="oidc|c-own6")
    from stoa.models import Brain
    s = client_db._stoa_session_factory()
    b = Brain(name="B", owner_id=owner_id); s.add(b); s.commit(); b_id = str(b.id); s.close()
    raw = _owner_token(client_db, owner_id, scope="write", brain_scope=uuid.UUID(a_id))
    hdr = {"Authorization": f"Bearer {raw}"}
    rb = client_db.post(f"/brains/{b_id}/maintenance", json={"kind": "lint"}, headers=hdr)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert rb.status_code == 404, f"A-scoped PAT reached sibling B: {rb.status_code} {rb.text!r}"


# ---------------------------------------------------------------- (2) per-finding prune
def _seed_two_orphan_pages(client_db, brain_id):
    """Two orphan pages (no in/out links, non-structural) → two actionable orphan_page findings.
    Returns (page1_id, page2_id)."""
    from stoa.models import Page
    s = client_db._stoa_session_factory()
    p1 = Page(brain_id=uuid.UUID(brain_id), path="entities/ghost1.md", kind="entity", body="# G1\n")
    p2 = Page(brain_id=uuid.UUID(brain_id), path="entities/ghost2.md", kind="entity", body="# G2\n")
    s.add_all([p1, p2]); s.commit()
    ids = (str(p1.id), str(p2.id)); s.close()
    return ids


def _page_exists(client_db, page_id):
    from stoa.models import Page
    s = client_db._stoa_session_factory()
    try:
        return s.get(Page, uuid.UUID(page_id)) is not None
    finally:
        s.close()


def test_per_finding_prune_applies_only_approved(client_db, tmp_path):
    # none-mode (default). Two orphan pages; approve ONLY the first → it is deleted, the second is
    # skipped and remains in the DB. apply_all defaults false, so the approved set alone decides.
    from stoa.api import deps
    from stoa.providers.storage import FilesystemStorage
    from stoa.providers.llm import FakeLLM
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_storage_dep] = lambda: FilesystemStorage(root=str(tmp_path))
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[])
    try:
        bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
        p1, p2 = _seed_two_orphan_pages(client_db, bid)
        r = client_db.post(f"/brains/{bid}/maintenance", json={
            "kind": "prune",
            "approved": [{"kind": "orphan_page", "target_id": p1}],
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["applied"] == 1, f"expected exactly the approved finding applied: {body}"
        assert body["skipped"] == 1, f"expected the un-approved finding skipped: {body}"
        assert not _page_exists(client_db, p1), "approved orphan page should be deleted"
        assert _page_exists(client_db, p2), "un-approved orphan page must remain"
    finally:
        app.dependency_overrides.pop(deps.get_storage_dep, None)
        app.dependency_overrides.pop(deps.get_llm_dep, None)


def test_prune_apply_all_still_applies_everything(client_db, tmp_path):
    # Back-compat: apply_all=True approves the whole set (the "select all" affordance).
    from stoa.api import deps
    from stoa.providers.storage import FilesystemStorage
    from stoa.providers.llm import FakeLLM
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_storage_dep] = lambda: FilesystemStorage(root=str(tmp_path))
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[])
    try:
        bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
        p1, p2 = _seed_two_orphan_pages(client_db, bid)
        r = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "prune", "apply_all": True})
        assert r.status_code == 200, r.text
        assert r.json()["applied"] == 2
        assert not _page_exists(client_db, p1) and not _page_exists(client_db, p2)
    finally:
        app.dependency_overrides.pop(deps.get_storage_dep, None)
        app.dependency_overrides.pop(deps.get_llm_dep, None)


def test_prune_no_approvals_applies_nothing(client_db):
    # Neither apply_all nor an approved set → nothing is applied (go/no-go default is NO).
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    p1, p2 = _seed_two_orphan_pages(client_db, bid)
    r = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "prune"})
    assert r.status_code == 200
    assert r.json()["applied"] == 0
    assert _page_exists(client_db, p1) and _page_exists(client_db, p2)


# ---------------------------------------------------------------- (3) the owner-only setter + BrainOut
def test_curation_shared_setter_owner_only_and_flips(client_db, monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    owner_id, bid = _seed_owner_and_brain(client_db, owner_subject="oidc|c-set-own")
    hdr = {"Authorization": f"Bearer {_owner_token(client_db, owner_id)}"}
    assert _curation_shared_in_db(client_db, bid) is False
    r = client_db.post(f"/brains/{bid}/curation-shared", json={"enabled": True}, headers=hdr)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert r.status_code == 200 and r.json() == {"curation_shared": True}
    assert _curation_shared_in_db(client_db, bid) is True


def test_curation_shared_setter_non_owner_403(client_db, monkeypatch):
    from stoa.api import deps
    from stoa.auth.identity import Identity
    from stoa.auth.deps import current_identity
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    _, bid = _seed_owner_and_brain(client_db, owner_subject="oidc|c-set-own2")
    # a non-owner identity (require_owner → 403 before any mutation)
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|c-rando", email="r@x.io", is_owner=False, source="oidc")
    r = client_db.post(f"/brains/{bid}/curation-shared", json={"enabled": True})
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert r.status_code == 403
    assert _curation_shared_in_db(client_db, bid) is False, "flag must be UNCHANGED by a non-owner"


def test_brain_out_carries_curation_shared(client_db):
    # none-mode: BrainOut surfaces curation_shared, defaulting false (single-user byte-identical).
    b = client_db.post("/brains", json={"name": "B"}).json()
    assert b["curation_shared"] is False
    g = client_db.get(f"/brains/{b['id']}").json()
    assert g["curation_shared"] is False


# ---------------------------------------------------------------- (4) byte-identical single-user
def test_none_mode_owner_can_lint_and_prune_unchanged(client_db):
    # none-mode (default): the implicit owner runs lint + prune exactly as before — no auth wall.
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    rl = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"})
    rp = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "prune", "apply_all": True})
    assert rl.status_code == 200 and rl.json()["kind"] == "lint"
    assert rp.status_code == 200 and rp.json()["kind"] == "prune"
    assert rp.json()["applied"] == 0 and rp.json()["skipped"] == 0  # clean brain
