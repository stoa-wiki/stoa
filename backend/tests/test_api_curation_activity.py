"""Tier 2 — the curate-activity feed read (knowledge-decision attribution, made VISIBLE).

Units A+B made every destructive curation decision (supersede / merge / delete) record a
brain-scoped `Event(kind="curate", actor_id, summary)` — the WHO / WHEN / WHY. This endpoint surfaces
those rows to the owner-gated Health tab:

  GET /brains/{id}/curation-activity  → [{actor: {id,name}|null, summary, at}], newest-first, capped.

Owner/curation-gated IDENTICALLY to POST /maintenance + the maintenance history (require_curation) —
the actor identity is legitimately visible to that gated viewer (mirrors SharedByOut, not the
privacy-limited added_by). This file exercises the read SHAPE + actor-label resolution + gate on the
real testcontainers pg17 client. The full gate matrix is re-attacked in the dedicated red-team.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone


# ----------------------------------------------------------------------- seeding helpers
def _mk_identity(client_db, subject, *, display_name="", email=None, is_owner=False):
    from stoa.models import Identity as IdentityRow
    s = client_db._stoa_session_factory()
    who = IdentityRow(subject=subject, email=(email if email is not None else f"{subject}@x.io"),
                      display_name=display_name, is_owner=is_owner)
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


def _seed_curate(client_db, brain_id, *, summary, actor_id=None, ts=None, kind="curate"):
    from stoa.models import Event
    s = client_db._stoa_session_factory()
    ev = Event(brain_id=uuid.UUID(brain_id), kind=kind, actor_id=actor_id, summary=summary,
               ts=ts or datetime.now(timezone.utc))
    s.add(ev); s.commit(); s.close()


def _grant(client_db, brain_id, identity_id, role):
    from stoa.repository_auth import add_grant
    s = client_db._stoa_session_factory()
    add_grant(s, uuid.UUID(brain_id), identity_id, role); s.commit(); s.close()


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


# =============================================================== shape + ordering + actor label
def test_curation_activity_newest_first_with_actor_label(client_db):
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    actor = _mk_identity(client_db, "acts|ada", display_name="Ada Lovelace")
    older = datetime(2026, 8, 1, 10, 0, tzinfo=timezone.utc)
    newer = datetime(2026, 8, 2, 10, 0, tzinfo=timezone.utc)
    _seed_curate(client_db, bid, summary='Deleted orphan page "entities/ghost.md"', actor_id=actor, ts=older)
    _seed_curate(client_db, bid, summary='Merged duplicate "acme" into "Acme"', actor_id=actor, ts=newer)

    r = client_db.get(f"/brains/{bid}/curation-activity")
    assert r.status_code == 200, r.text
    rows = r.json()
    assert len(rows) == 2
    # newest-first
    assert rows[0]["summary"].startswith("Merged duplicate")
    assert rows[1]["summary"].startswith("Deleted orphan page")
    # actor label resolves to the display name (owner-gated viewer sees the identity legitimately)
    assert rows[0]["actor"] == {"id": str(actor), "name": "Ada Lovelace"}
    # each row carries a timestamp
    assert rows[0]["at"] and rows[1]["at"]


def test_curation_activity_actor_label_fallbacks(client_db):
    """display_name → email → short-uuid, exactly like SharedByOut (NOT the added_by 'member')."""
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    email_only = _mk_identity(client_db, "acts|noname", display_name="", email="curator@stoa.dev")
    ghost = uuid.uuid4()  # an actor_id with no surviving identity row (deleted identity)
    _seed_curate(client_db, bid, summary="by-email", actor_id=email_only,
                 ts=datetime(2026, 8, 2, tzinfo=timezone.utc))
    _seed_curate(client_db, bid, summary="by-uuid", actor_id=ghost,
                 ts=datetime(2026, 8, 1, tzinfo=timezone.utc))

    rows = {row["summary"]: row for row in client_db.get(f"/brains/{bid}/curation-activity").json()}
    assert rows["by-email"]["actor"]["name"] == "curator@stoa.dev"
    # deleted identity → the raw email never leaks; fall back to a short uuid label
    assert rows["by-uuid"]["actor"]["name"] == str(ghost)[:8]


def test_curation_activity_null_actor_serializes_null(client_db):
    # none-mode / legacy rows carry a NULL actor → the field is null (frontend renders "you"/"unattributed").
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    _seed_curate(client_db, bid, summary='Superseded claim "old" with "new"', actor_id=None)
    r = client_db.get(f"/brains/{bid}/curation-activity")
    assert r.status_code == 200
    assert r.json()[0]["actor"] is None


def test_curation_activity_only_curate_kind(client_db):
    # The feed is the curation audit log ONLY — a lint/query/ingest Event must never surface here.
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    _seed_curate(client_db, bid, summary="a real curate decision", kind="curate")
    _seed_curate(client_db, bid, summary="a lint run", kind="lint")
    _seed_curate(client_db, bid, summary="a query", kind="query")
    rows = client_db.get(f"/brains/{bid}/curation-activity").json()
    assert [row["summary"] for row in rows] == ["a real curate decision"]


def test_curation_activity_same_tx_events_order_is_deterministic(client_db):
    """Several curate events can share an identical Event.ts (e.g. sealed within the same microsecond,
    or — as here — stamped with an explicit shared ts). Ordering by ts alone would then be
    nondeterministic, so a capped feed could truncate a run's decisions arbitrarily / hide one. The
    query's Event.id tie-break must make the order STABLE across requests (so truncation is
    deterministic). Seed several curate rows with the SAME explicit ts (the B₁ seal keeps a caller-set
    ts; it only stamps a Python wall-clock when ts is None), then assert two reads return the SAME order
    — and a capped read returns the SAME deterministic prefix each time."""
    from stoa.models import Event
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    shared_ts = datetime(2026, 8, 3, 12, 0, tzinfo=timezone.utc)
    s = client_db._stoa_session_factory()
    for i in range(6):
        s.add(Event(brain_id=uuid.UUID(bid), kind="curate", summary=f"same-tx decision {i}",
                    ts=shared_ts))
    s.commit(); s.close()  # explicit identical ts → forces the ts collision the id tie-break resolves

    first = [row["summary"] for row in client_db.get(f"/brains/{bid}/curation-activity").json()]
    second = [row["summary"] for row in client_db.get(f"/brains/{bid}/curation-activity").json()]
    assert len(first) == 6
    assert first == second, "same-tx event order must be stable across requests"
    # all six timestamps are identical (proving the tie-break, not ts, is what orders them)
    ats = {row["at"] for row in client_db.get(f"/brains/{bid}/curation-activity").json()}
    assert len(ats) == 1, f"expected identical ts for same-tx rows, got {ats}"
    # a capped feed returns the SAME deterministic prefix every time (never an arbitrary subset)
    capped_a = [r["summary"] for r in client_db.get(f"/brains/{bid}/curation-activity?limit=3").json()]
    capped_b = [r["summary"] for r in client_db.get(f"/brains/{bid}/curation-activity?limit=3").json()]
    assert len(capped_a) == 3 and capped_a == capped_b == first[:3]


def test_curation_activity_empty_for_fresh_brain(client_db):
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    r = client_db.get(f"/brains/{bid}/curation-activity")
    assert r.status_code == 200
    assert r.json() == []


def test_curation_activity_limit_caps_rows(client_db):
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    for i in range(5):
        _seed_curate(client_db, bid, summary=f"decision {i}",
                     ts=datetime(2026, 8, 1, 0, i, tzinfo=timezone.utc))
    r = client_db.get(f"/brains/{bid}/curation-activity?limit=3")
    assert r.status_code == 200
    assert len(r.json()) == 3


def test_curation_activity_scoped_to_brain(client_db):
    # A brain's feed returns ONLY that brain's curate rows — never a sibling's (query filters brain_id).
    x = client_db.post("/brains", json={"name": "X"}).json()["id"]
    y = client_db.post("/brains", json={"name": "Y"}).json()["id"]
    _seed_curate(client_db, y, summary="a Y-only decision")
    assert client_db.get(f"/brains/{x}/curation-activity").json() == []
    assert len(client_db.get(f"/brains/{y}/curation-activity").json()) == 1


def test_curation_activity_unknown_brain_404(client_db):
    missing = "11111111-1111-1111-1111-111111111111"
    assert client_db.get(f"/brains/{missing}/curation-activity").status_code == 404


# =============================================================== end-to-end: a REAL prune populates it
def test_curation_activity_surfaces_a_real_prune_decision(client_db, tmp_path):
    """Prove the feed is wired to the REAL curate-event write path (not just hand-seeded rows): run a
    real prune that deletes an orphan page, then the activity feed shows that decision's summary."""
    from stoa.api import deps
    from stoa.providers.storage import FilesystemStorage
    from stoa.providers.llm import FakeLLM
    from stoa.models import Page
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_storage_dep] = lambda: FilesystemStorage(root=str(tmp_path))
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[])
    try:
        bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
        s = client_db._stoa_session_factory()
        p = Page(brain_id=uuid.UUID(bid), path="entities/orphan.md", kind="entity", body="# o")
        s.add(p); s.commit(); pid = str(p.id); s.close()
        r = client_db.post(f"/brains/{bid}/maintenance", json={
            "kind": "prune", "approved": [{"kind": "orphan_page", "target_id": pid}]})
        assert r.status_code == 200, r.text
        rows = client_db.get(f"/brains/{bid}/curation-activity").json()
        assert any("orphan.md" in row["summary"] and "elete" in row["summary"] for row in rows)
    finally:
        app.dependency_overrides.pop(deps.get_storage_dep, None)
        app.dependency_overrides.pop(deps.get_llm_dep, None)


# =============================================================== owner-gate (same as maintenance history)
def test_curation_activity_owner_ok(client_db, monkeypatch):
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "ca|own1", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner)
    hdr = {"Authorization": f"Bearer {_token(client_db, owner, scope='write')}"}
    r = client_db.get(f"/brains/{bid}/curation-activity", headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 200, f"owner denied curation-activity: {r.status_code} {r.text!r}"


def test_curation_activity_read_grantee_403(client_db, monkeypatch):
    """A READ-grantee (even with a write-scoped PAT + curation_shared ON) must 403 — identical to
    lint/prune/history: the curation audit log is a write-tier, owner-scoped record."""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "ca|own2", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=True)
    reader = _mk_identity(client_db, "ca|reader2")
    _grant(client_db, bid, reader, "read")
    hdr = {"Authorization": f"Bearer {_token(client_db, reader, scope='write')}"}
    r = client_db.get(f"/brains/{bid}/curation-activity", headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 403, f"read-grantee read curation-activity: {r.status_code} {r.text!r}"


def test_curation_activity_write_grantee_gated_on_flag(client_db, monkeypatch):
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "ca|own3", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=False)
    writer = _mk_identity(client_db, "ca|writer3")
    _grant(client_db, bid, writer, "write")
    hdr = {"Authorization": f"Bearer {_token(client_db, writer, scope='write')}"}
    r_off = client_db.get(f"/brains/{bid}/curation-activity", headers=hdr)
    ohdr = {"Authorization": f"Bearer {_token(client_db, owner, scope='write')}"}
    client_db.post(f"/brains/{bid}/curation-shared", json={"enabled": True}, headers=ohdr)
    r_on = client_db.get(f"/brains/{bid}/curation-activity", headers=hdr)
    _none(monkeypatch)
    assert r_off.status_code == 403, f"write-grantee w/ flag off: {r_off.text!r}"
    assert r_on.status_code == 200, f"write-grantee denied after share: {r_on.text!r}"


def test_curation_activity_cross_owner_token_404(client_db, monkeypatch):
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "ca|own4", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, curation_shared=True)
    stranger = _mk_identity(client_db, "ca|stranger4")  # no grant
    hdr = {"Authorization": f"Bearer {_token(client_db, stranger, scope='write')}"}
    r = client_db.get(f"/brains/{bid}/curation-activity", headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 404, f"stranger read curation-activity: {r.status_code} {r.text!r}"


def test_curation_activity_brainscoped_pat_wrong_brain_404(client_db, monkeypatch):
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "ca|own5", is_owner=True)
    x = _mk_brain(client_db, owner_id=owner, curation_shared=True, name="X")
    y = _mk_brain(client_db, owner_id=owner, curation_shared=True, name="Y")
    writer = _mk_identity(client_db, "ca|writer5")
    _grant(client_db, x, writer, "write")
    _grant(client_db, y, writer, "write")
    hdr = {"Authorization": f"Bearer {_token(client_db, writer, scope='write', brain_scope=uuid.UUID(y))}"}
    r = client_db.get(f"/brains/{x}/curation-activity", headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 404, f"Y-scoped PAT read X's curation-activity: {r.status_code} {r.text!r}"
