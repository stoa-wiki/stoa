"""Arm-3 cell O6 (P1) — F type-merge × sharing role × B₁ seal (the three-way pairwise cell).

A WRITE-grantee on a `curation_shared=True` brain applies a `duplicate_type` merge over the REAL
`/maintenance` prune route. Assert the composed invariants across the three axes:
  * F merge applies through the reversible ledger (loser aliased into winner, node re-pointed);
  * the `curate` Event attributes the GRANTEE (server-derived `actor_id`, never the owner / a body field);
  * the B₁ hash-chain still `verify_chain`s CLEAN after the sealed curate event lands;
  * ACCESS: a read-grantee → 403, a cross-owner token → 404, and the OWNER always succeeds.

The single-axis pieces exist (`test_maintenance_vocab_consolidation` proves the apply-path + a read-
grantee 403; `test_event_chain`/`test_api_history_integrity` prove the seal). This is the combined cell:
the grantee-attributed merge + a clean chain + the full role matrix, end-to-end over the real transport.
"""
from __future__ import annotations

import uuid

from stoa.vocab_models import STATUS_APPROVED, STATUS_MERGED, STATUS_PROPOSED

FLOOR = 2  # maintenance_type_merge_recurrence_floor default


# ----------------------------------------------------------------------- seeding helpers
def _oidc(monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)


def _none(monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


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


def _token(client_db, identity_id, *, scope):
    from stoa.auth.tokens import mint_token
    s = client_db._stoa_session_factory()
    raw, _ = mint_token(s, identity_id, name="tok", scope=scope); s.commit()
    s.close()
    return raw


def _seed_mergeable_vocab(client_db, brain_id):
    """A pending duplicate_type: loser 'Company' (proposed, recurs) → winner 'Organization', plus a
    node typed under the loser with its raw label retained. Returns (loser_id, winner_id, node_id)."""
    from stoa.models import Node
    from stoa.vocab_models import EntityType, TypeMergeSuggestion
    s = client_db._stoa_session_factory()
    buid = uuid.UUID(brain_id)
    winner = EntityType(brain_id=buid, canonical_label="Organization", status=STATUS_APPROVED)
    loser = EntityType(brain_id=buid, canonical_label="Company", status=STATUS_PROPOSED,
                       usage_count=FLOOR)
    s.add_all([winner, loser]); s.flush()
    s.add(TypeMergeSuggestion(brain_id=buid, kind="entity", source_type_id=loser.id,
                              target_type_id=winner.id, similarity=0.85, status="pending"))
    node = Node(brain_id=buid, name="Acme", type="Company", canonical_type_id=loser.id)
    s.add(node); s.commit()
    ids = (loser.id, winner.id, node.id)
    s.close()
    return ids


def _apply_deps(client_db, tmp_path):
    """A real prune write-through needs storage + llm (mirrors the curation-activity prune test)."""
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    from stoa.providers.storage import FilesystemStorage
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_storage_dep] = lambda: FilesystemStorage(root=str(tmp_path))
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[])


def _clear_apply_deps(client_db):
    from stoa.api import deps
    app = client_db._stoa_app
    app.dependency_overrides.pop(deps.get_storage_dep, None)
    app.dependency_overrides.pop(deps.get_llm_dep, None)


def _prune_body(loser_id):
    return {"kind": "prune", "approved": [{"kind": "duplicate_type", "target_id": str(loser_id)}]}


# =============================================================== the combined write-grantee cell
def test_write_grantee_merge_attributes_grantee_and_chain_verifies_clean(client_db, tmp_path, monkeypatch):
    _oidc(monkeypatch)
    _apply_deps(client_db, tmp_path)
    try:
        owner = _mk_identity(client_db, "o6|owner", is_owner=True)
        writer = _mk_identity(client_db, "o6|writer")
        bid = _mk_brain(client_db, owner_id=owner, curation_shared=True)
        _grant(client_db, bid, writer, "write")
        loser_id, winner_id, node_id = _seed_mergeable_vocab(client_db, bid)
        # Seal a prior event so the merge's curate lands at seq>=1 and must LINK to a real tail — a
        # multi-link chain (not a lone genesis) is a stronger "still verifies" guarantee.
        from stoa.events import record_event
        s0 = client_db._stoa_session_factory()
        record_event(s0, brain_id=uuid.UUID(bid), kind="ingest", summary="seed history")
        s0.commit(); s0.close()

        hdr = {"Authorization": f"Bearer {_token(client_db, writer, scope='write')}"}
        r = client_db.post(f"/brains/{bid}/maintenance", json=_prune_body(loser_id), headers=hdr)
        assert r.status_code == 200, f"write-grantee merge denied: {r.status_code} {r.text!r}"
        assert r.json()["applied"] >= 1, f"the duplicate_type merge did not apply: {r.text!r}"

        from stoa.events import verify_chain
        from stoa.models import Event, Node
        from stoa.vocab import resolve_type
        from stoa.vocab_models import EntityType, TypeMerge
        s = client_db._stoa_session_factory()
        buid = uuid.UUID(bid)
        # F: merged via the reversible ledger — loser aliased into winner, node re-pointed, raw kept.
        loser = s.get(EntityType, loser_id)
        node = s.get(Node, node_id)
        assert loser.status == STATUS_MERGED and loser.merged_into_id == winner_id
        assert node.canonical_type_id == winner_id and node.type == "Company"
        assert resolve_type(s, loser_id) == winner_id
        ledger = s.query(TypeMerge).filter_by(loser_id=loser_id, status="applied").one()
        assert str(node_id) in (ledger.remapped_ids or [])
        # Attribution: the curate Event is stamped with the GRANTEE's identity id (server-derived).
        ev = s.query(Event).filter_by(brain_id=buid, kind="curate").one()
        assert ev.actor_id == writer, "curate Event must attribute the write-GRANTEE, not the owner"
        assert ev.actor_id != owner
        assert "Company" in ev.summary and "Organization" in ev.summary
        # B₁: the sealed curate event leaves the hash-chain intact.
        chain = verify_chain(s, buid)
        assert chain.ok is True, f"B₁ chain broke after the merge: {chain.reason} {chain.detail}"
        assert chain.verified_count >= 2, "the prior event + the merge's curate both seal into the chain"
        s.close()
    finally:
        _clear_apply_deps(client_db)
        _none(monkeypatch)


def test_read_grantee_merge_403(client_db, monkeypatch):
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "o6|owner2", is_owner=True)
    reader = _mk_identity(client_db, "o6|reader2")
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=True)  # even with sharing ON
    _grant(client_db, bid, reader, "read")
    hdr = {"Authorization": f"Bearer {_token(client_db, reader, scope='write')}"}
    r = client_db.post(f"/brains/{bid}/maintenance",
                       json=_prune_body(uuid.uuid4()), headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 403, f"read-grantee applied a type merge: {r.status_code} {r.text!r}"


def test_cross_owner_token_merge_404(client_db, monkeypatch):
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "o6|owner3", is_owner=True)
    stranger = _mk_identity(client_db, "o6|stranger3")  # no grant at all
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=True)
    hdr = {"Authorization": f"Bearer {_token(client_db, stranger, scope='write')}"}
    r = client_db.post(f"/brains/{bid}/maintenance",
                       json=_prune_body(uuid.uuid4()), headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 404, f"stranger reached a foreign brain's merge: {r.status_code} {r.text!r}"


def test_owner_merge_always_succeeds_and_attributes_owner(client_db, tmp_path, monkeypatch):
    _oidc(monkeypatch)
    _apply_deps(client_db, tmp_path)
    try:
        owner = _mk_identity(client_db, "o6|owner4", is_owner=True)
        bid = _mk_brain(client_db, owner_id=owner, curation_shared=False)  # owner needs no sharing flag
        loser_id, winner_id, _node = _seed_mergeable_vocab(client_db, bid)
        hdr = {"Authorization": f"Bearer {_token(client_db, owner, scope='write')}"}
        r = client_db.post(f"/brains/{bid}/maintenance", json=_prune_body(loser_id), headers=hdr)
        assert r.status_code == 200, f"owner merge denied: {r.status_code} {r.text!r}"
        assert r.json()["applied"] >= 1

        from stoa.events import verify_chain
        from stoa.models import Event
        s = client_db._stoa_session_factory()
        buid = uuid.UUID(bid)
        ev = s.query(Event).filter_by(brain_id=buid, kind="curate").one()
        assert ev.actor_id == owner
        assert verify_chain(s, buid).ok is True
        s.close()
    finally:
        _clear_apply_deps(client_db)
        _none(monkeypatch)
