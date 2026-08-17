"""B₁ — the owner-gated history-integrity endpoint (the Health-tab 'history verified ✓' signal).

  GET /brains/{id}/history-integrity  → {ok, verified_count, legacy_count, total, broken_seq, reason}

Gated IDENTICALLY to /curation-activity + /maintenance (require_curation) so the Health tab loads
consistently for the same owner/curation viewers. This exercises the read shape + the OK/broken verdict
+ the gate on the real testcontainers pg17 client.
"""
from __future__ import annotations

import uuid

from sqlalchemy import update

from stoa.models import Event


def _seal(client_db, bid, kind, summary):
    """Append one SEALED event via the real record_event chokepoint (own txn → advisory lock releases)."""
    from stoa.events import record_event
    s = client_db._stoa_session_factory()
    record_event(s, brain_id=uuid.UUID(bid), kind=kind, summary=summary)
    s.commit(); s.close()


def _mk_identity(client_db, subject, *, is_owner=False):
    from stoa.models import Identity as IdentityRow
    s = client_db._stoa_session_factory()
    who = IdentityRow(subject=subject, email=f"{subject}@x.io", is_owner=is_owner)
    s.add(who); s.commit(); ident_id = who.id; s.close()
    return ident_id


def _mk_brain(client_db, *, owner_id, name="research"):
    from stoa.models import Brain
    s = client_db._stoa_session_factory()
    b = Brain(name=name, owner_id=owner_id)
    s.add(b); s.commit(); bid = str(b.id); s.close()
    return bid


def _token(client_db, identity_id, *, scope="write"):
    from stoa.auth.tokens import mint_token
    s = client_db._stoa_session_factory()
    raw, _ = mint_token(s, identity_id, name="tok", scope=scope); s.commit(); s.close()
    return raw


def _oidc(monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)


def _none(monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_history_integrity_ok_on_clean_chain(client_db):
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    for i in range(3):
        _seal(client_db, bid, "ingest", f"event {i}")
    r = client_db.get(f"/brains/{bid}/history-integrity")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["verified_count"] == 3
    assert body["broken_seq"] is None


def test_history_integrity_empty_brain_ok(client_db):
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    body = client_db.get(f"/brains/{bid}/history-integrity").json()
    assert body["ok"] is True
    assert body["total"] == 0


def test_history_integrity_reports_broken_after_tamper(client_db):
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    for i in range(3):
        _seal(client_db, bid, "curate", f"decision {i}")
    # tamper: rewrite seq 1's summary (Core UPDATE bypasses the ORM seal + the backstop)
    s = client_db._stoa_session_factory()
    s.execute(update(Event).where(Event.brain_id == uuid.UUID(bid), Event.seq == 1)
              .values(summary="FORGED"))
    s.commit(); s.close()

    body = client_db.get(f"/brains/{bid}/history-integrity").json()
    assert body["ok"] is False
    assert body["broken_seq"] == 1
    assert body["reason"] == "entry_hash_mismatch"


def test_history_integrity_owner_ok(client_db, monkeypatch):
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "hi|own1", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner)
    hdr = {"Authorization": f"Bearer {_token(client_db, owner)}"}
    r = client_db.get(f"/brains/{bid}/history-integrity", headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 200, f"owner denied history-integrity: {r.status_code} {r.text!r}"


def test_history_integrity_cross_owner_token_404(client_db, monkeypatch):
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "hi|own2", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner)
    stranger = _mk_identity(client_db, "hi|stranger2")  # no grant
    hdr = {"Authorization": f"Bearer {_token(client_db, stranger)}"}
    r = client_db.get(f"/brains/{bid}/history-integrity", headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 404, f"stranger read history-integrity: {r.status_code} {r.text!r}"


def test_history_integrity_unknown_brain_404(client_db):
    missing = "11111111-1111-1111-1111-111111111111"
    assert client_db.get(f"/brains/{missing}/history-integrity").status_code == 404


# --- The import tamper verdict must reach the REAL /rebuild client path -----------------------------

def _install_bundle_providers(client_db, tmp_path):
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    from stoa.providers.storage import FilesystemStorage
    app = client_db._stoa_app
    storage = FilesystemStorage(root=str(tmp_path))
    app.dependency_overrides[deps.get_storage_dep] = lambda: storage
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[])
    return storage


def test_rebuild_response_reports_history_verified_true_on_honest_bundle(client_db, tmp_path):
    """import_brain already computes history_verified, but nothing surfaced it on a real client
    path. The /rebuild response must carry the verdict — True for an honest export→rebuild."""
    _install_bundle_providers(client_db, tmp_path)
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    for i in range(3):
        _seal(client_db, bid, "curate", f"decision {i}")
    assert client_db.post(f"/brains/{bid}/export").status_code == 200

    rr = client_db.post(f"/brains/{bid}/rebuild")
    assert rr.status_code == 200, rr.text
    body = rr.json()
    assert body["history_verified"] is True
    assert body["history_broken_seq"] is None


def test_rebuild_response_reports_history_verified_false_on_doctored_bundle(client_db, tmp_path):
    """A doctored bundle (a summary edited WITHOUT fixing the downstream hashes) must land
    history_verified=False on the /rebuild response — the verdict reaches the client, not just the
    ImportSummary."""
    import uuid
    from stoa.bundle import layout, serialize
    storage = _install_bundle_providers(client_db, tmp_path)
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    for i in range(3):
        _seal(client_db, bid, "curate", f"decision {i}")
    assert client_db.post(f"/brains/{bid}/export").status_code == 200

    # doctor seq 1's summary WITHOUT recomputing its (or any downstream) entry_hash
    key = layout.graph_key(uuid.UUID(bid), "events")
    recs = serialize.load_jsonl(storage.get(key))
    next(r for r in recs if r["seq"] == 1)["summary"] = "FORGED — undetected?"
    storage.put(key, serialize.dump_jsonl(recs))

    rr = client_db.post(f"/brains/{bid}/rebuild")
    assert rr.status_code == 200, rr.text
    body = rr.json()
    assert body["history_verified"] is False
    assert body["history_broken_seq"] == 1
