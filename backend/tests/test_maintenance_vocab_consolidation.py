"""The OPTIONAL, batched, ignorable vocabulary-consolidation surface on the
Health/Maintenance tab, built as a NEW maintenance finding-kind so it inherits the whole
scan→per-item-approve→confirm→curate-Event→audit UX for free (the NO-OVERLOAD design).

What this proves:
  * the detector surfaces a PENDING TypeMergeSuggestion (queued by canonicalize) as a
    `duplicate_type` (entity) / `duplicate_relation` (relation) merge PROPOSAL — carrying the pair
    ids + the similarity — but ONLY above a recurrence floor (a one-off is NOT surfaced);
  * a burst collapses: multiple pending suggestions for ONE source type group to ONE finding;
  * applying a `duplicate_type` finding routes THROUGH vocab.apply_type_merge (reversible, ledger-
    backed) — NOT a bespoke merge — re-pointing node.canonical_type_id, moving usage_count, marking
    the suggestion applied, AND recording a `curate` Event (who/when/why → the curation-activity feed);
  * the raw node.type is NEVER overwritten (reversibility stays lossless — the red-team lodestar);
  * it is owner-gated by the existing require_curation — a read-grantee is refused at the route;
  * `duplicate_relation` is report-only (F1 ships a reversible merge only for entity types; a relation
    merge would be a bespoke merge, out of F3 scope), so it's surfaced for awareness, never applied.
"""
from __future__ import annotations

import uuid

from sqlalchemy import select

from stoa.maintenance.detect import _duplicate_types, lint
from stoa.maintenance.resolve import ACTION_BY_KIND, apply_resolution, plan_resolutions
from stoa.maintenance.schemas import Finding
from stoa.models import Event, Node
from stoa.repository import create_brain
from stoa.vocab import resolve_type
from stoa.vocab_models import (
    STATUS_APPROVED,
    STATUS_MERGED,
    STATUS_PROPOSED,
    EntityType,
    RelationType,
    TypeMerge,
    TypeMergeSuggestion,
)

FLOOR = 2  # mirrors the shipped default (maintenance_type_merge_recurrence_floor)


# ── helpers ──────────────────────────────────────────────────────────────────────────────────────
def _brain(session):
    b = create_brain(session, name="B")
    session.flush()
    return b


def _etype(session, brain, label, *, status=STATUS_APPROVED, usage_count=0):
    et = EntityType(brain_id=brain.id, canonical_label=label, status=status, usage_count=usage_count)
    session.add(et)
    session.flush()
    return et


def _rtype(session, brain, label, *, status=STATUS_APPROVED, usage_count=0):
    rt = RelationType(brain_id=brain.id, canonical_label=label, status=status, usage_count=usage_count)
    session.add(rt)
    session.flush()
    return rt


def _suggest(session, brain, *, source, target, similarity=0.85, kind="entity"):
    s = TypeMergeSuggestion(brain_id=brain.id, kind=kind, source_type_id=source.id,
                            target_type_id=target.id, similarity=similarity, status="pending")
    session.add(s)
    session.flush()
    return s


# ── detector: recurrence floor ─────────────────────────────────────────────────────────────────
def test_detector_surfaces_suggestion_above_floor(db_session):
    b = _brain(db_session)
    target = _etype(db_session, b, "Organization")
    source = _etype(db_session, b, "Company", status=STATUS_PROPOSED, usage_count=FLOOR)  # recurs
    _suggest(db_session, b, source=source, target=target, similarity=0.85)

    findings = _duplicate_types(db_session, b.id, floor=FLOOR)
    assert len(findings) == 1
    f = findings[0]
    assert f.kind == "duplicate_type"
    assert f.target_id == str(source.id)      # the would-be LOSER (mirrors merge_node's target=dup)
    assert f.related_id == str(target.id)     # the would-be WINNER
    assert f.subject == "Company" and f.related_label == "Organization"
    assert "85" in f.detail                   # the similarity surfaces in the (jargon-free) detail


def test_detector_skips_one_off_below_floor(db_session):
    b = _brain(db_session)
    target = _etype(db_session, b, "Organization")
    source = _etype(db_session, b, "Company", status=STATUS_PROPOSED, usage_count=1)  # a one-off
    _suggest(db_session, b, source=source, target=target)

    assert _duplicate_types(db_session, b.id, floor=FLOOR) == []   # anti-flooding: not surfaced


def test_detector_grouping_collapses_a_burst_for_one_source(db_session):
    # ONE source with TWO pending suggestions (against two different targets) → ONE finding, the
    # higher-similarity target (a burst collapses to a small review set).
    b = _brain(db_session)
    org = _etype(db_session, b, "Organization")
    biz = _etype(db_session, b, "Business")
    source = _etype(db_session, b, "Company", status=STATUS_PROPOSED, usage_count=FLOOR)
    _suggest(db_session, b, source=source, target=org, similarity=0.81)
    _suggest(db_session, b, source=source, target=biz, similarity=0.90)  # the stronger match

    findings = _duplicate_types(db_session, b.id, floor=FLOOR)
    assert len(findings) == 1
    assert findings[0].related_id == str(biz.id)      # kept the highest-similarity target
    assert findings[0].related_label == "Business"


def test_detector_skips_already_merged_source(db_session):
    b = _brain(db_session)
    target = _etype(db_session, b, "Organization")
    source = _etype(db_session, b, "Company", status=STATUS_MERGED, usage_count=FLOOR)  # already merged
    _suggest(db_session, b, source=source, target=target)

    assert _duplicate_types(db_session, b.id, floor=FLOOR) == []


def test_detector_relation_suggestion_uses_duplicate_relation_kind(db_session):
    b = _brain(db_session)
    target = _rtype(db_session, b, "works_at")
    source = _rtype(db_session, b, "employed_by", status=STATUS_PROPOSED, usage_count=FLOOR)
    _suggest(db_session, b, source=source, target=target, kind="relation", similarity=0.88)

    findings = _duplicate_types(db_session, b.id, floor=FLOOR)
    assert len(findings) == 1
    assert findings[0].kind == "duplicate_relation"
    assert findings[0].subject == "employed_by" and findings[0].related_label == "works_at"


def test_clean_brain_has_no_type_findings(db_session):
    b = _brain(db_session)
    assert _duplicate_types(db_session, b.id, floor=FLOOR) == []


# ── lint() wiring ────────────────────────────────────────────────────────────────────────────────
def test_lint_includes_duplicate_type(db_session):
    b = _brain(db_session)
    target = _etype(db_session, b, "Organization")
    source = _etype(db_session, b, "Company", status=STATUS_PROPOSED, usage_count=FLOOR)
    _suggest(db_session, b, source=source, target=target)

    report = lint(db_session, b.id, type_merge_recurrence_floor=FLOOR)
    assert any(f.kind == "duplicate_type" for f in report.findings)


# ── ACTION_BY_KIND ─────────────────────────────────────────────────────────────────────────────
def test_action_table_maps_type_merge_kinds():
    assert ACTION_BY_KIND["duplicate_type"] == "merge_type"
    # relations have no reversible merge primitive yet → surfaced for awareness, never applied.
    assert ACTION_BY_KIND["duplicate_relation"] == "none"


def test_duplicate_relation_is_report_only(db_session):
    f = Finding(kind="duplicate_relation", target_id=str(uuid.uuid4()),
                related_id=str(uuid.uuid4()), subject="employed_by", related_label="works_at")
    res = plan_resolutions([f])
    assert res[0].action == "none"
    assert apply_resolution(db_session, res[0]) is False   # never mutates


# ── apply: routes through apply_type_merge (reversible, ledger-backed) + curate Event ─────────────
def test_apply_duplicate_type_routes_through_apply_type_merge(db_session):
    b = _brain(db_session)
    winner = _etype(db_session, b, "Organization")
    loser = _etype(db_session, b, "Company", status=STATUS_PROPOSED, usage_count=FLOOR)
    sug = _suggest(db_session, b, source=loser, target=winner)
    # a node typed under the loser, with its RAW label retained (the reversible-mapping-layer point)
    node = Node(brain_id=b.id, name="Acme", type="Company", canonical_type_id=loser.id)
    db_session.add(node)
    db_session.flush()

    [res] = plan_resolutions(_duplicate_types(db_session, b.id, floor=FLOOR))
    assert res.action == "merge_type"
    actor = uuid.uuid4()
    changed = apply_resolution(db_session, res, actor_id=actor)
    assert changed is True

    db_session.refresh(loser)
    db_session.refresh(node)
    db_session.refresh(sug)
    # merged via apply_type_merge: loser aliased into winner, node re-pointed, alias chain resolves
    assert loser.status == STATUS_MERGED and loser.merged_into_id == winner.id
    assert node.canonical_type_id == winner.id
    assert node.type == "Company"                              # raw label NEVER overwritten
    assert resolve_type(db_session, loser.id) == winner.id
    # the reversible LEDGER row exists (so unmerge stays lossless) and records the re-pointed node
    ledger = db_session.execute(
        select(TypeMerge).where(TypeMerge.loser_id == loser.id)).scalars().first()
    assert ledger is not None and ledger.status == "applied"
    assert str(node.id) in (ledger.remapped_ids or [])
    # the pending suggestion is marked applied (provenance)
    assert sug.status == "applied"
    # a curate Event landed for the curation-activity feed, attributed to the actor, in plain English
    ev = db_session.execute(
        select(Event).where(Event.brain_id == b.id, Event.kind == "curate")).scalars().first()
    assert ev is not None and ev.actor_id == actor
    assert "Company" in ev.summary and "Organization" in ev.summary


def test_apply_duplicate_type_no_ops_when_loser_is_a_merge_winner(db_session):
    """A stale Health-tab finding whose SOURCE is itself a merge winner (merging into it would
    CHAIN, which apply_type_merge now refuses) must gracefully NO-OP (return False) — never 500."""
    from stoa.vocab import apply_type_merge
    b = _brain(db_session)
    winner = _etype(db_session, b, "Organization")
    mid = _etype(db_session, b, "Company", status=STATUS_PROPOSED, usage_count=FLOOR)
    other = _etype(db_session, b, "Firm", status=STATUS_PROPOSED)
    apply_type_merge(db_session, other.id, mid.id)     # Firm→Company: Company is now a merge winner
    # a stale finding proposing Company→Organization would induce a CHAIN → must no-op, not raise/500
    f = Finding(kind="duplicate_type", target_id=str(mid.id), related_id=str(winner.id),
                subject="Company", related_label="Organization")
    [res] = plan_resolutions([f])
    assert res.action == "merge_type"
    assert apply_resolution(db_session, res) is False


def test_apply_duplicate_type_is_idempotent_when_already_merged(db_session):
    # A stale finding whose source is already merged must NOT double-merge (no cycle, no crash).
    b = _brain(db_session)
    winner = _etype(db_session, b, "Organization")
    loser = _etype(db_session, b, "Company", status=STATUS_MERGED, usage_count=FLOOR)
    loser.merged_into_id = winner.id
    db_session.flush()
    f = Finding(kind="duplicate_type", target_id=str(loser.id), related_id=str(winner.id),
                subject="Company", related_label="Organization")
    [res] = plan_resolutions([f])
    assert apply_resolution(db_session, res) is False          # no-op, idempotent


# ── e2e over the real transport: a duplicate_type finding surfaces via POST /maintenance ─────────
def test_lint_via_api_surfaces_duplicate_type(client_db):
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    s = client_db._stoa_session_factory()
    brain_uuid = uuid.UUID(bid)
    winner = EntityType(brain_id=brain_uuid, canonical_label="Organization", status=STATUS_APPROVED)
    loser = EntityType(brain_id=brain_uuid, canonical_label="Company", status=STATUS_PROPOSED,
                       usage_count=FLOOR)
    s.add_all([winner, loser]); s.flush()
    s.add(TypeMergeSuggestion(brain_id=brain_uuid, kind="entity", source_type_id=loser.id,
                              target_type_id=winner.id, similarity=0.85, status="pending"))
    s.commit(); s.close()

    r = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"})
    assert r.status_code == 200, r.text
    dup = next(f for f in r.json()["findings"] if f["kind"] == "duplicate_type")
    assert {dup["subject"], dup["related_label"]} == {"Company", "Organization"}
    assert dup["related_id"]                                    # the winner id is carried through


# ── owner-gate: a read-grantee cannot apply a type merge (require_curation, mirrors the red-team) ──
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


def test_prune_duplicate_type_owner_gated_read_grantee_403(client_db, monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    owner = _mk_identity(client_db, "oidc|f3-own", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=True)  # even with curation shared
    reader = _mk_identity(client_db, "oidc|f3-reader")
    _grant(client_db, bid, reader, "read")
    hdr = {"Authorization": f"Bearer {_token(client_db, reader, scope='write')}"}
    r = client_db.post(f"/brains/{bid}/maintenance",
                       json={"kind": "prune",
                             "approved": [{"kind": "duplicate_type", "target_id": str(uuid.uuid4())}]},
                       headers=hdr)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert r.status_code == 403, f"read-grantee applied a type merge: {r.status_code} {r.text!r}"
