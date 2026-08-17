"""RED-TEAM — the OSS-launch batch's attribution surface (knowledge-decision attribution +
auditable edits + the portable bundle's two NEW attribution fields).

Both parallel attackers confirmed the batch introduced NO client-reachable hole — the maintenance /
curation-activity gate holds and the live chat/maintenance attribution paths are server-derived. What
remains are OPERATOR / BACKUP-level trust-boundary hardenings on code THIS BATCH added to the UNTRUSTED
bundle importer (cross-instance import / restore-from-backup / the /rebuild route). This suite is the
re-runnable record of every attack + its verdict.

Attacks & verdicts
------------------
HARDENED (this suite drives the fix — failing-first, then green):
  0. copy-then-export escalation → RESOLVED. POST /brains/{id}/copy used to require only READ
     (require_brain("read")), so a mere READ-grantee of a SHARED brain could duplicate it into a
     brain they OWN and then /export the copy — walking off with the whole portable bundle even
     though /export is owner-only. FIX: copy now requires WRITE (require_brain("write")), so the
     escalation is closed at the FIRST step — a read-grantee is 403'd on /copy and never reaches an
     ownable duplicate. A trusted write-collaborator (or the owner) may still fork; none-mode's
     implicit owner is unaffected (byte-identical). See test_read_grantee_cannot_copy_then_export
     (+ the full gate matrix in tests/test_auth_brain_copy.py::test_copy_requires_write_access).
  1. bundle claim self-FKs (superseded_by AND its sibling contradicts) → a FOREIGN brain's claim
     (importer's second-pass self-FK wiring did a PK-only `session.get(Claim, ...)`, NOT scoped to the
      brain being imported → a crafted bundle could cross-link a claim to another brain's claim).
     FIX: the second pass only links when the resolved target's brain_id == the brain being imported;
     otherwise it leaves the self-FK NULL. See test_import_superseded_by_refuses_cross_brain_link +
     test_import_contradicts_refuses_cross_brain_link (both self-FKs are wired in the same pass, so both
     get the identical guard).
  2. bundle Event.actor_id honored verbatim
     (`record_to_event_kwargs` + the Event upsert wrote a bundle-provided actor_id as-is → a crafted
      bundle could name a real local identity as the actor of a decision they never made, and an honest
      cross-instance transfer's foreign actor_id would DANGLE — contradicting serialize.py's "opaque/
      inert on import" promise).
     FIX: on import an actor_id is kept ONLY if it resolves to an EXISTING local identities row;
     otherwise it is NULLed ("unattributed"). A non-local id (foreign-instance OR attacker-invented)
     can never be written verbatim. Residual (operator-trust, not a client hole): a bundle naming a
     GENUINE local identity is kept — there is no on-import record of who "legitimately" acted, so the
     membership check is the defensible line ("NULL unless it resolves to a local identity row").
     See test_import_event_actor_id_nulled_when_not_local_identity (+ the honest-case preserve test).

DEFENDED (confirmed already-safe; regression-proofed here so they can't silently regress):
  3. the curate/lint actor is SERVER-DERIVED (from the authenticated caller), never the request body —
     an injected actor_id in the /maintenance body is ignored; the stored curate Event carries the
     CALLER's identities.id. See test_maintenance_request_schema_ignores_injected_actor_id (schema) +
     test_maintenance_body_injected_actor_id_is_ignored (end-to-end, real token/request).
  4. atomicity — every APPLIED destructive curation action (supersede / delete / merge) writes EXACTLY
     ONE curate Event (count of curate Events == count of applied actions).
     See test_prune_writes_exactly_one_curate_event_per_applied_action.
  5. GET /brains/{id}/curation-activity is brain-scoped + owner/curation-gated (a read-grantee /
     non-shared write-grantee / cross-owner / mis-scoped PAT all fail closed; only that brain's
     kind="curate" rows surface). Already covered THOROUGHLY by tests/test_api_curation_activity.py
     (shape/scoping/only-curate/null-actor) and tests/test_redteam_curation_e7.py + test_redteam_
     curation.py (the full owner-gate attack matrix) — NOT duplicated here.

The DB-backed tests run against the real testcontainers pg17 fixture (db_session / client_db).
"""
from __future__ import annotations

import uuid

from stoa.bundle import layout, serialize
from stoa.bundle.export import export_full
from stoa.bundle.importer import import_brain
from stoa.models import Brain, Claim, Event, Identity as IdentityRow, Node, Page
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain


# =========================================================================================
# 0. HARDENED — the copy-then-export escalation is closed at the copy step (copy needs WRITE)
# =========================================================================================
def test_read_grantee_cannot_copy_then_export(client_db, monkeypatch):
    """RESOLVED (this batch drives the fix). Re-attack the copy-then-export escalation: a READ-grantee
    of a SHARED brain drives the FIRST step of the chain — POST /brains/{id}/copy — over the real
    token path (read grant + read PAT, oidc mode). It must now be 403'd (copy requires WRITE), so the
    reader never obtains an ownable duplicate to /export. The escalation path no longer exists.

    FAILS pre-fix (copy was require_brain("read") → 201, the reader gets a copy they own + can export);
    PASSES post-fix (require_brain("write") → 403 at the copy step)."""
    import uuid as _uuid
    from stoa.repository_auth import add_grant

    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|rt-copy-own", is_owner=True)
    reader = _mk_identity(client_db, "oidc|rt-copy-reader")   # NON-owner, read grant only
    bid = _mk_brain(client_db, owner_id=owner, name="shared")
    s = client_db._stoa_session_factory()
    add_grant(s, _uuid.UUID(bid), reader, "read"); s.commit(); s.close()

    hdr = {"Authorization": f"Bearer {_token(client_db, reader, scope='read')}"}
    r = client_db.post(f"/brains/{bid}/copy", json={"name": "stolen"}, headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 403, (
        f"read-grantee copied a shared brain — the copy-then-export path is still open: "
        f"{r.status_code} {r.text!r}")


# =========================================================================================
# 1. HARDENED — bundle claim.superseded_by cannot cross-link to a foreign brain's claim
# =========================================================================================
def test_import_superseded_by_refuses_cross_brain_link(db_session, tmp_path):
    """A crafted bundle whose claim's superseded_by points at ANOTHER brain's claim must NOT be linked
    on import. superseded_by is a self-FK the DB does NOT brain-scope (it references claims.id, any
    claim), so the guard is application-level: the second-pass wiring links ONLY when the resolved
    target belongs to the SAME brain being imported — else it leaves superseded_by NULL.

    FAILS pre-fix (the PK-only session.get resolves the foreign claim → cross-link persists);
    PASSES post-fix (the brain_id scope refuses it)."""
    storage = FilesystemStorage(root=str(tmp_path))

    # A FOREIGN brain with its own claim — the illicit cross-link target.
    victim = create_brain(db_session, name="Victim"); db_session.flush()
    vnode = Node(brain_id=victim.id, name="Zed", type="person"); db_session.add(vnode); db_session.flush()
    foreign = Claim(brain_id=victim.id, node_id=vnode.id, text="foreign claim", status="active")
    db_session.add(foreign); db_session.flush()
    foreign_id = foreign.id

    # The brain we import, with a normal (superseded) claim.
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Alice", type="person"); db_session.add(n); db_session.flush()
    c = Claim(brain_id=b.id, node_id=n.id, text="alice claim", status="superseded")
    db_session.add(c); db_session.flush()
    c_id = c.id

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")

    # TAMPER B's bundle: point its claim's superseded_by at the FOREIGN brain's claim id.
    claims = serialize.load_jsonl(storage.get(layout.graph_key(b.id, "claims")))
    for rec in claims:
        if rec["id"] == str(c_id):
            rec["superseded_by"] = str(foreign_id)
    storage.put(layout.graph_key(b.id, "claims"), serialize.dump_jsonl(claims))

    # Re-import ONLY brain B (the foreign brain V survives untouched).
    db_session.delete(db_session.get(Brain, b.id)); db_session.flush()
    import_brain(db_session, storage, FakeLLM(responses=[]), b.id); db_session.flush()

    c2 = db_session.query(Claim).filter_by(brain_id=b.id, text="alice claim").one()
    assert c2.superseded_by is None, "cross-brain superseded_by must be refused (left NULL), not linked"
    assert db_session.get(Claim, foreign_id) is not None, "the foreign brain's claim must be untouched"


def test_import_contradicts_refuses_cross_brain_link(db_session, tmp_path):
    """Sibling self-FK to superseded_by: a crafted bundle whose claim's `contradicts` points at ANOTHER
    brain's claim must NOT be linked on import either. `contradicts` is also a self-FK the DB does NOT
    brain-scope, wired in the SAME second pass, so it carries the identical cross-brain hazard and gets
    the identical guard — link only when the resolved target belongs to the brain being imported.

    (Same-brain `contradicts` preservation is covered by test_bundle_roundtrip::
    test_roundtrip_preserves_supersession_and_answer_page.)
    FAILS pre-fix (PK-only session.get cross-links); PASSES post-fix (brain_id scope refuses it)."""
    storage = FilesystemStorage(root=str(tmp_path))

    # A FOREIGN brain with its own claim — the illicit cross-link target.
    victim = create_brain(db_session, name="Victim"); db_session.flush()
    vnode = Node(brain_id=victim.id, name="Zed", type="person"); db_session.add(vnode); db_session.flush()
    foreign = Claim(brain_id=victim.id, node_id=vnode.id, text="foreign claim", status="active")
    db_session.add(foreign); db_session.flush()
    foreign_id = foreign.id

    # The brain we import, with a normal claim.
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Alice", type="person"); db_session.add(n); db_session.flush()
    c = Claim(brain_id=b.id, node_id=n.id, text="alice claim", status="active")
    db_session.add(c); db_session.flush()
    c_id = c.id

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")

    # TAMPER B's bundle: point its claim's contradicts at the FOREIGN brain's claim id.
    claims = serialize.load_jsonl(storage.get(layout.graph_key(b.id, "claims")))
    for rec in claims:
        if rec["id"] == str(c_id):
            rec["contradicts"] = str(foreign_id)
    storage.put(layout.graph_key(b.id, "claims"), serialize.dump_jsonl(claims))

    # Re-import ONLY brain B (the foreign brain V survives untouched).
    db_session.delete(db_session.get(Brain, b.id)); db_session.flush()
    import_brain(db_session, storage, FakeLLM(responses=[]), b.id); db_session.flush()

    c2 = db_session.query(Claim).filter_by(brain_id=b.id, text="alice claim").one()
    assert c2.contradicts is None, "cross-brain contradicts must be refused (left NULL), not linked"
    assert db_session.get(Claim, foreign_id) is not None, "the foreign brain's claim must be untouched"


def test_import_superseded_by_preserved_within_same_brain(db_session, tmp_path):
    """Don't over-refuse: a legitimate SAME-BRAIN superseded_by link still survives the round-trip
    (the brain_id scope must reject only cross-brain targets). Mirrors test_bundle_roundtrip.py's
    honest-case coverage; kept here so the two guard directions live side by side."""
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Alice", type="person"); db_session.add(n); db_session.flush()
    older = Claim(brain_id=b.id, node_id=n.id, text="joined 2019", status="superseded")
    db_session.add(older); db_session.flush()
    newer = Claim(brain_id=b.id, node_id=n.id, text="joined 2020", status="active")
    db_session.add(newer); db_session.flush()
    older.superseded_by = newer.id; db_session.flush()

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    db_session.delete(db_session.get(Brain, b.id)); db_session.flush()
    import_brain(db_session, storage, FakeLLM(responses=[]), b.id); db_session.flush()

    old2 = db_session.query(Claim).filter_by(brain_id=b.id, text="joined 2019").one()
    new2 = db_session.query(Claim).filter_by(brain_id=b.id, text="joined 2020").one()
    assert old2.superseded_by == new2.id, "a same-brain superseded_by link must survive import"


# =========================================================================================
# 2. HARDENED — bundle Event.actor_id is NULLed unless it resolves to a local identity
# =========================================================================================
def test_import_event_actor_id_nulled_when_not_local_identity(db_session, tmp_path):
    """A bundle Event's actor_id is UNTRUSTED. An id that does NOT resolve to a local identities row —
    a foreign-instance actor from an honest transfer, OR an attacker-invented id — is NULLed
    ("unattributed") on import, never written verbatim. So a crafted bundle cannot dangle a foreign id
    or attribute a decision to a non-existent local person.

    FAILS pre-fix (actor_id honored verbatim); PASSES post-fix (non-local id NULLed)."""
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()
    foreign_actor = uuid.uuid4()   # NOT a local identities.id
    ev = Event(brain_id=b.id, kind="curate", actor_id=foreign_actor, summary="Superseded 'x' with 'y'")
    db_session.add(ev); db_session.flush()
    eid = ev.id

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    db_session.delete(db_session.get(Brain, b.id)); db_session.flush()
    import_brain(db_session, storage, FakeLLM(responses=[]), b.id); db_session.flush()

    ev2 = db_session.get(Event, eid)
    assert ev2 is not None
    assert ev2.actor_id is None, "a non-local bundle actor_id must be NULLed on import, not honored"
    assert ev2.summary == "Superseded 'x' with 'y'", "the human-readable reason still travels"


def test_import_event_actor_id_preserved_when_local_identity(db_session, tmp_path):
    """Don't over-null the honest case: a bundle Event whose actor_id DOES resolve to an EXISTING
    local identities row is preserved — genuine local attribution survives the round-trip. (identities
    is not brain-scoped, so it survives the brain delete + fresh re-import.)"""
    storage = FilesystemStorage(root=str(tmp_path))
    who = IdentityRow(subject="oidc|local-curator", email="curator@x.io", display_name="Curator")
    db_session.add(who); db_session.flush()
    who_id = who.id

    b = create_brain(db_session, name="B"); db_session.flush()
    ev = Event(brain_id=b.id, kind="curate", actor_id=who_id, summary="Merged 'a' into 'A'")
    db_session.add(ev); db_session.flush()
    eid = ev.id

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    db_session.delete(db_session.get(Brain, b.id)); db_session.flush()
    import_brain(db_session, storage, FakeLLM(responses=[]), b.id); db_session.flush()

    ev2 = db_session.get(Event, eid)
    assert ev2 is not None and ev2.actor_id == who_id, "a local-identity actor must be preserved"
    assert ev2.summary == "Merged 'a' into 'A'"


# =========================================================================================
# 3. DEFENDED — the curate actor is server-derived; an injected body actor_id is ignored
# =========================================================================================
def test_maintenance_request_schema_ignores_injected_actor_id():
    """The MaintenanceRequest schema declares NO actor_id field (pydantic ignores unknown keys by
    default), so an attacker cannot even smuggle an actor through the request body shape — the route
    derives WHO acted solely from actor_identity_id(authenticated identity)."""
    from stoa.api.schemas import MaintenanceRequest
    req = MaintenanceRequest(kind="prune", actor_id=str(uuid.uuid4()))
    assert not hasattr(req, "actor_id"), "MaintenanceRequest must not carry a body-provided actor_id"


def test_maintenance_body_injected_actor_id_is_ignored(client_db, monkeypatch, tmp_path):
    """End-to-end: an authed OWNER runs a real prune (deleting an orphan page) with an injected
    `actor_id` naming a BYSTANDER identity in the body. The stored curate Event must carry the
    CALLER's identities.id (server-derived), never the injected bystander id."""
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM as _FakeLLM
    from stoa.providers.storage import FilesystemStorage as _FSStorage

    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|inj-own", is_owner=True)
    bystander = _mk_identity(client_db, "oidc|inj-bystander")     # the id the attacker tries to smuggle
    bid = _mk_brain(client_db, owner_id=owner)
    (pid,) = _seed_orphans(client_db, bid, n=1, prefix="injg")

    app = client_db._stoa_app
    app.dependency_overrides[deps.get_storage_dep] = lambda: _FSStorage(root=str(tmp_path))
    app.dependency_overrides[deps.get_llm_dep] = lambda: _FakeLLM(responses=[])
    try:
        hdr = {"Authorization": f"Bearer {_token(client_db, owner, scope='write')}"}
        r = client_db.post(f"/brains/{bid}/maintenance", json={
            "kind": "prune",
            "approved": [{"kind": "orphan_page", "target_id": pid}],
            "actor_id": str(bystander),   # <-- injected; must be ignored
        }, headers=hdr)
        assert r.status_code == 200, r.text
    finally:
        app.dependency_overrides.pop(deps.get_storage_dep, None)
        app.dependency_overrides.pop(deps.get_llm_dep, None)
    _none(monkeypatch)

    s = client_db._stoa_session_factory()
    try:
        curate = s.query(Event).filter_by(brain_id=uuid.UUID(bid), kind="curate").all()
        assert curate, "the prune should have written a curate event"
        assert all(e.actor_id == owner for e in curate), (
            f"curate actor must be the caller {owner}, not the injected {bystander}: "
            f"{[e.actor_id for e in curate]}")
        assert all(e.actor_id != bystander for e in curate), "the injected actor must never be stamped"
    finally:
        s.close()


# =========================================================================================
# 4. DEFENDED — atomicity: one curate Event per applied destructive action
# =========================================================================================
def test_prune_writes_exactly_one_curate_event_per_applied_action(db_session):
    """Each APPLIED destructive curation action (supersede / delete / merge) writes EXACTLY ONE curate
    Event — the count of curate Events equals the number of applied actions, so the audit log can never
    over- or under-count a run's decisions. (Report-only findings apply nothing and write nothing;
    run_lint's own Event is kind="lint", not "curate".)"""
    from stoa.maintenance.pipeline import run_prune

    actor = uuid.uuid4()
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Alice", type="person"); db_session.add(n); db_session.flush()
    old = Claim(brain_id=b.id, node_id=n.id, text="joined 2019", status="active")
    db_session.add(old); db_session.flush()
    db_session.add(Claim(brain_id=b.id, node_id=n.id, text="joined 2020", status="active",
                         contradicts=old.id))
    db_session.add(Page(brain_id=b.id, path="entities/lonely.md", kind="entity", body="x"))
    db_session.flush()

    result = run_prune(db_session, b.id, approve=lambda _r: True, actor_id=actor)
    applied = result.summary()["applied"]
    curate = db_session.query(Event).filter_by(brain_id=b.id, kind="curate").all()

    assert applied >= 2, f"expected a supersede + a delete to apply, got applied={applied}"
    assert len(curate) == applied, (
        f"one curate event per applied action expected: {len(curate)} events vs {applied} applied")
    assert all(e.actor_id == actor for e in curate), "the server-derived actor stamps every curate event"


# ----------------------------------------------------------------- client_db seeding helpers
def _mk_identity(client_db, subject, *, is_owner=False):
    s = client_db._stoa_session_factory()
    who = IdentityRow(subject=subject, email=f"{subject}@x.io", is_owner=is_owner)
    s.add(who); s.commit()
    ident_id = who.id
    s.close()
    return ident_id


def _mk_brain(client_db, *, owner_id, curation_shared=False, name="research"):
    s = client_db._stoa_session_factory()
    b = Brain(name=name, owner_id=owner_id, curation_shared=curation_shared)
    s.add(b); s.commit()
    bid = str(b.id)
    s.close()
    return bid


def _token(client_db, identity_id, *, scope, brain_scope=None):
    from stoa.auth.tokens import mint_token
    s = client_db._stoa_session_factory()
    raw, _ = mint_token(s, identity_id, name="tok", scope=scope, brain_scope=brain_scope); s.commit()
    s.close()
    return raw


def _seed_orphans(client_db, brain_id, n=1, prefix="ghost"):
    s = client_db._stoa_session_factory()
    pages = [Page(brain_id=uuid.UUID(brain_id), path=f"entities/{prefix}{i}.md",
                  kind="entity", body=f"# G{i}\n") for i in range(n)]
    s.add_all(pages); s.commit()
    ids = [str(p.id) for p in pages]; s.close()
    return ids


def _oidc(monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)


def _none(monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
