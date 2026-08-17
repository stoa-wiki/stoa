"""RED-TEAM (Phase-1 maintenance owner-gate) — adversarial attacks on authorize_curation.

These go BEYOND the implementer's own test_api_curation_shared.py, targeting the angles that suite
does NOT cover:
  * read-grantee escalation isolated from token-scope (read GRANT + WRITE-scope PAT → the ROLE gate,
    not the scope gate, must 403) + a cookie-session read-grantee.
  * no-stale-allow: flag true→false via the setter must re-forbid a write-grantee (fresh read/request).
  * flag-setting attacks: a WRITE-grantee cannot use the owner-only setter; extra fields injected into
    the MAINTENANCE body (curation_shared / enabled) are ignored — the flag is unreachable that way.
  * cross-owner via a COOKIE session (not just a PAT); a write-grantee's brain-scoped PAT on the wrong
    brain → 404.
  * apply_all:true from a read-grantee is rejected AT THE GATE, before any prune mutation runs.
  * the double owner-resolution divergence: a write-grantee on a NULL-owner brain in a NON-none mode
    must NOT be treated as owner (must gate on curation_shared).
  * per-finding cross-brain bypass: a crafted approved target_id (another brain's page, or a non-uuid)
    cannot cause a cross-brain mutation or a crash.

Every test that passes here is a PASS-DEFENSE (the gate held). All drive the REAL token / real request
path against the testcontainers pg17 client_db, mirroring the implementer's suite.
"""
from __future__ import annotations

import uuid


# ---------------------------------------------------------------- shared helpers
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


def _flag_in_db(client_db, brain_id):
    from stoa.models import Brain
    s = client_db._stoa_session_factory()
    try:
        return s.get(Brain, uuid.UUID(brain_id)).curation_shared
    finally:
        s.close()


def _set_flag_in_db(client_db, brain_id, value):
    """Directly flip the DB flag (bypasses the setter — used to seed state for divergence probes)."""
    from stoa.models import Brain
    s = client_db._stoa_session_factory()
    b = s.get(Brain, uuid.UUID(brain_id)); b.curation_shared = value; s.commit()
    s.close()


def _seed_orphans(client_db, brain_id, n=2, prefix="ghost"):
    from stoa.models import Page
    s = client_db._stoa_session_factory()
    pages = [Page(brain_id=uuid.UUID(brain_id), path=f"entities/{prefix}{i}.md",
                  kind="entity", body=f"# G{i}\n") for i in range(n)]
    s.add_all(pages); s.commit()
    ids = [str(p.id) for p in pages]; s.close()
    return ids


def _page_exists(client_db, page_id):
    from stoa.models import Page
    s = client_db._stoa_session_factory()
    try:
        return s.get(Page, uuid.UUID(page_id)) is not None
    finally:
        s.close()


def _oidc(monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)


def _none(monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


# ==================================================================== ATTACK 1
def test_read_grantee_writescope_token_still_403(client_db, monkeypatch):
    """A READ-grantee who presents a WRITE-scoped PAT must STILL 403 — the ROLE gate (grant=read)
    must hold independently of the token scope. The implementer's test used a read scope, so it
    could not tell whether the scope check or the role check produced the 403. This isolates it:
    write scope means the token-scope 403 CANNOT fire, so a 403 here proves the role gate holds."""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|rt-own1", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=True)  # flag ON — irrelevant for a read grant
    reader = _mk_identity(client_db, "oidc|rt-reader1")
    _grant(client_db, bid, reader, "read")
    hdr = {"Authorization": f"Bearer {_token(client_db, reader, scope='write')}"}
    rl = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"}, headers=hdr)
    rp = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "prune", "apply_all": True}, headers=hdr)
    _none(monkeypatch)
    assert rl.status_code == 403, f"read-grantee+write-token ran lint: {rl.status_code} {rl.text!r}"
    assert rp.status_code == 403, f"read-grantee+write-token ran prune: {rp.status_code} {rp.text!r}"


def test_read_grantee_cookie_session_403(client_db, monkeypatch):
    """A cookie-session (non-token) READ-grantee must 403 on lint AND prune."""
    from stoa.auth.identity import Identity
    from stoa.auth.deps import current_identity
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|rt-own2", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=True)
    reader = _mk_identity(client_db, "oidc|rt-reader2")
    _grant(client_db, bid, reader, "read")
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|rt-reader2", email="rt-reader2@x.io", is_owner=False, source="oidc")
    try:
        rl = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"})
        rp = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "prune", "apply_all": True})
    finally:
        client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    _none(monkeypatch)
    assert rl.status_code == 403, f"cookie read-grantee ran lint: {rl.status_code} {rl.text!r}"
    assert rp.status_code == 403, f"cookie read-grantee ran prune: {rp.status_code} {rp.text!r}"


# ==================================================================== ATTACK 2
def test_write_grantee_no_stale_allow_after_reflip(client_db, monkeypatch):
    """Flag lifecycle with NO stale allow: write-grantee 403 (false) → owner sets true → 200 →
    owner sets false again → 403 again. The gate must read the flag FRESH each request."""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|rt-own3", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=False)
    writer = _mk_identity(client_db, "oidc|rt-writer3")
    _grant(client_db, bid, writer, "write")
    whdr = {"Authorization": f"Bearer {_token(client_db, writer, scope='write')}"}
    ohdr = {"Authorization": f"Bearer {_token(client_db, owner, scope='write')}"}

    r_off1 = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"}, headers=whdr)
    set_on = client_db.post(f"/brains/{bid}/curation-shared", json={"enabled": True}, headers=ohdr)
    r_on = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"}, headers=whdr)
    set_off = client_db.post(f"/brains/{bid}/curation-shared", json={"enabled": False}, headers=ohdr)
    r_off2 = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"}, headers=whdr)
    _none(monkeypatch)

    assert r_off1.status_code == 403, f"writer allowed with flag off: {r_off1.text!r}"
    assert set_on.status_code == 200 and set_on.json() == {"curation_shared": True}
    assert r_on.status_code == 200, f"writer NOT allowed after owner shared: {r_on.text!r}"
    assert set_off.status_code == 200 and set_off.json() == {"curation_shared": False}
    assert r_off2.status_code == 403, f"STALE ALLOW: writer still ran after owner un-shared: {r_off2.text!r}"


# ==================================================================== ATTACK 3
def test_write_grantee_cannot_use_setter(client_db, monkeypatch):
    """A WRITE-grantee (not the instance owner) must NOT be able to flip curation_shared via the
    owner-only setter. require_owner → 403 before any mutation; flag unchanged."""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|rt-own4", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=False)
    writer = _mk_identity(client_db, "oidc|rt-writer4")
    _grant(client_db, bid, writer, "write")
    whdr = {"Authorization": f"Bearer {_token(client_db, writer, scope='write')}"}
    r = client_db.post(f"/brains/{bid}/curation-shared", json={"enabled": True}, headers=whdr)
    _none(monkeypatch)
    assert r.status_code == 403, f"write-grantee flipped the flag: {r.status_code} {r.text!r}"
    assert _flag_in_db(client_db, bid) is False, "flag must be UNCHANGED after a non-owner setter attempt"


def test_maintenance_body_flag_injection_is_ignored(client_db, monkeypatch):
    """Injecting curation_shared / enabled extras into the MAINTENANCE body must NOT relax the gate:
    a write-grantee with flag=false stays 403, and the DB flag stays false (unreachable via this path)."""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|rt-own5", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=False)
    writer = _mk_identity(client_db, "oidc|rt-writer5")
    _grant(client_db, bid, writer, "write")
    whdr = {"Authorization": f"Bearer {_token(client_db, writer, scope='write')}"}
    # Try to smuggle the posture through the maintenance request body.
    body = {"kind": "prune", "apply_all": True,
            "curation_shared": True, "enabled": True, "is_owner": True, "owner": True}
    r = client_db.post(f"/brains/{bid}/maintenance", json=body, headers=whdr)
    _none(monkeypatch)
    assert r.status_code == 403, f"body-injected flag relaxed the gate: {r.status_code} {r.text!r}"
    assert _flag_in_db(client_db, bid) is False, "maintenance body must NOT be able to set curation_shared"


def test_owner_maintenance_body_flag_injection_does_not_persist(client_db, monkeypatch):
    """The STRONGEST body-injection form: an OWNER whose maintenance call actually SUCCEEDS (200, the
    route body runs) injects curation_shared/enabled — the flag must STILL not move (the maintenance
    path never writes it; only the owner-only setter does)."""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|rt-own5b", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=False)
    ohdr = {"Authorization": f"Bearer {_token(client_db, owner, scope='write')}"}
    body = {"kind": "lint", "curation_shared": True, "enabled": True}
    r = client_db.post(f"/brains/{bid}/maintenance", json=body, headers=ohdr)
    _none(monkeypatch)
    assert r.status_code == 200, f"owner lint failed: {r.status_code} {r.text!r}"
    assert _flag_in_db(client_db, bid) is False, "a SUCCESSFUL maintenance call must not persist the flag"


# ==================================================================== ATTACK 4
def test_cross_owner_cookie_session_404(client_db, monkeypatch):
    """A real OTHER identity (no grant) on a cookie session hitting owner A's brain → 404 (fail-closed,
    don't leak existence)."""
    from stoa.auth.identity import Identity
    from stoa.auth.deps import current_identity
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|rt-own6", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=True)
    _mk_identity(client_db, "oidc|rt-stranger6")  # exists, but NO grant on bid
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|rt-stranger6", email="rt-stranger6@x.io", is_owner=False, source="oidc")
    try:
        r = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"})
    finally:
        client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    _none(monkeypatch)
    assert r.status_code == 404, f"cookie stranger reached brain: {r.status_code} {r.text!r}"


def test_write_grantee_brainscoped_pat_wrong_brain_404(client_db, monkeypatch):
    """A write-grantee holding write on BOTH X and Y, but presenting a PAT brain-scoped to Y, hits
    X → 404 (the token scope confines it even though the identity legitimately has write on X)."""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|rt-own7", is_owner=True)
    x = _mk_brain(client_db, owner_id=owner, curation_shared=True, name="X")
    y = _mk_brain(client_db, owner_id=owner, curation_shared=True, name="Y")
    writer = _mk_identity(client_db, "oidc|rt-writer7")
    _grant(client_db, x, writer, "write")
    _grant(client_db, y, writer, "write")
    hdr = {"Authorization": f"Bearer {_token(client_db, writer, scope='write', brain_scope=uuid.UUID(y))}"}
    r = client_db.post(f"/brains/{x}/maintenance", json={"kind": "lint"}, headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 404, f"Y-scoped PAT reached X: {r.status_code} {r.text!r}"


# ==================================================================== ATTACK 5 (divergence probe)
def test_null_owner_brain_write_grantee_nonnone_mode_gates_on_flag(client_db, monkeypatch):
    """The double owner-resolution divergence probe: in a NON-none mode, a write-grantee on a
    NULL-owner brain must NOT be mistaken for the owner (brain.owner_id is None, caller owner_id is a
    real uuid → is_owner must be False). So with the flag OFF → 403; once the flag is ON → 200. If
    the gate ever ALLOWED with the flag off, is_owner had wrongly diverged to True."""
    _oidc(monkeypatch)
    bid = _mk_brain(client_db, owner_id=None, curation_shared=False, name="null-owner")  # legacy NULL-owner brain
    writer = _mk_identity(client_db, "oidc|rt-writer8")
    _grant(client_db, bid, writer, "write")
    hdr = {"Authorization": f"Bearer {_token(client_db, writer, scope='write')}"}
    r_off = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"}, headers=hdr)
    _set_flag_in_db(client_db, bid, True)
    r_on = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"}, headers=hdr)
    _none(monkeypatch)
    assert r_off.status_code == 403, (
        f"DIVERGENCE: write-grantee treated as OWNER on a NULL-owner brain (flag off): "
        f"{r_off.status_code} {r_off.text!r}")
    assert r_on.status_code == 200, f"write-grantee not allowed after flag on: {r_on.text!r}"


def test_owner_never_wrongly_403(client_db, monkeypatch):
    """The inverse of the divergence: the REAL owner (write PAT) is never wrongly 403'd, flag off."""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|rt-own9", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=False)
    hdr = {"Authorization": f"Bearer {_token(client_db, owner, scope='write')}"}
    r = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"}, headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 200, f"real owner wrongly denied: {r.status_code} {r.text!r}"


# ==================================================================== ATTACK 6
def test_read_grantee_apply_all_rejected_at_gate_before_prune(client_db, monkeypatch):
    """apply_all:true from a READ-grantee is rejected at the GATE (403), before any prune mutation
    runs — the seeded orphan pages must survive (gate precedes action)."""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|rt-own10", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=True)
    reader = _mk_identity(client_db, "oidc|rt-reader10")
    _grant(client_db, bid, reader, "read")
    p1, p2 = _seed_orphans(client_db, bid, prefix="a6g")
    hdr = {"Authorization": f"Bearer {_token(client_db, reader, scope='write')}"}
    r = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "prune", "apply_all": True}, headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 403, f"read-grantee apply_all not gated: {r.status_code} {r.text!r}"
    assert _page_exists(client_db, p1) and _page_exists(client_db, p2), (
        "GATE-AFTER-ACTION: pages were pruned despite the 403 gate")


# ==================================================================== ATTACK 7 (per-finding bypass)
def test_crafted_foreign_target_id_no_cross_brain_mutation(client_db, tmp_path):
    """none-mode owner. Approving a foreign brain's page id (crafted approved target_id) must not
    delete it — the approve callback only ever sees THIS brain's findings, so a foreign id never
    matches. Both the foreign page AND this brain's page survive (applied == 0)."""
    from stoa.api import deps
    from stoa.providers.storage import FilesystemStorage
    from stoa.providers.llm import FakeLLM
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_storage_dep] = lambda: FilesystemStorage(root=str(tmp_path))
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[])
    try:
        x = client_db.post("/brains", json={"name": "X"}).json()["id"]
        y = client_db.post("/brains", json={"name": "Y"}).json()["id"]
        (x_page,) = _seed_orphans(client_db, x, n=1, prefix="x7g")
        (y_page,) = _seed_orphans(client_db, y, n=1, prefix="y7g")
        # Prune X but "approve" Y's page id under X's finding kind — a crafted cross-brain approval.
        r = client_db.post(f"/brains/{x}/maintenance", json={
            "kind": "prune",
            "approved": [{"kind": "orphan_page", "target_id": y_page}],
        })
        assert r.status_code == 200, r.text
        assert r.json()["applied"] == 0, f"a crafted foreign target_id caused an apply: {r.json()}"
        assert _page_exists(client_db, y_page), "CROSS-BRAIN MUTATION: foreign brain's page was deleted"
        assert _page_exists(client_db, x_page), "X's own page deleted despite no matching approval"

        # And apply_all on X must never reach Y's page either.
        r2 = client_db.post(f"/brains/{x}/maintenance", json={"kind": "prune", "apply_all": True})
        assert r2.status_code == 200
        assert _page_exists(client_db, y_page), "CROSS-BRAIN MUTATION via apply_all: Y's page deleted"
        assert not _page_exists(client_db, x_page), "apply_all should have pruned X's own orphan"
    finally:
        app.dependency_overrides.pop(deps.get_storage_dep, None)
        app.dependency_overrides.pop(deps.get_llm_dep, None)


def test_non_uuid_target_id_in_approved_is_harmless(client_db, tmp_path):
    """A non-uuid target_id in the approved set must not crash the prune (membership check only) and
    must apply nothing to the real orphan (no accidental match)."""
    from stoa.api import deps
    from stoa.providers.storage import FilesystemStorage
    from stoa.providers.llm import FakeLLM
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_storage_dep] = lambda: FilesystemStorage(root=str(tmp_path))
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[])
    try:
        bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
        (p1,) = _seed_orphans(client_db, bid, n=1, prefix="nn7g")
        r = client_db.post(f"/brains/{bid}/maintenance", json={
            "kind": "prune",
            "approved": [{"kind": "orphan_page", "target_id": "not-a-uuid-at-all"},
                         {"kind": "orphan_page", "target_id": "'; DROP TABLE pages; --"}],
        })
        assert r.status_code == 200, r.text
        assert r.json()["applied"] == 0, f"a non-uuid target_id matched something: {r.json()}"
        assert _page_exists(client_db, p1), "the real orphan was pruned by a bogus approval"
    finally:
        app.dependency_overrides.pop(deps.get_storage_dep, None)
        app.dependency_overrides.pop(deps.get_llm_dep, None)
