"""E7 — Maintenance UX rework: the ADDITIVE API surface the reworked review UI reads.

Three additive, backward-compatible things (the existing POST /maintenance contract stays):
  1. FindingOut now carries related_id + preview fields (subject, related_label) so the UI can render
     a plain-English before→after (which node survives a merge, which claim a supersede invalidates,
     the page/link path a delete/report is about) without re-parsing the machine detail string.
  2. MaintenanceOut(prune) returns per-item `outcomes` (kind/target_id/applied/reason/subject), not
     just the applied/skipped counts, so the UI shows what happened to EACH finding + why.
  3. A gated GET /brains/{id}/maintenance/history returns recent MaintenanceJob rows
     (kind/mode/status/applied_changes/created_at), same owner/curation gate as POST /maintenance.

The gate is re-verified in test_redteam_curation_e7.py (the 13-attack red-team extended to the new
route). This file exercises the response SHAPE + history read on the real testcontainers pg17 client.
"""
from __future__ import annotations

import uuid


def _seed_two_orphans(client_db, brain_id, prefix="e7g"):
    from stoa.models import Page
    s = client_db._stoa_session_factory()
    p1 = Page(brain_id=uuid.UUID(brain_id), path=f"entities/{prefix}1.md", kind="entity", body="# g1")
    p2 = Page(brain_id=uuid.UUID(brain_id), path=f"entities/{prefix}2.md", kind="entity", body="# g2")
    s.add_all([p1, p2]); s.commit()
    ids = (str(p1.id), str(p2.id)); s.close()
    return ids


def _seed_dup_nodes(client_db, brain_id):
    from stoa.models import Node
    s = client_db._stoa_session_factory()
    a = Node(brain_id=uuid.UUID(brain_id), name="Acme", type="org")
    b = Node(brain_id=uuid.UUID(brain_id), name="acme", type="org")  # case-variant dup
    s.add_all([a, b]); s.commit(); s.close()


# =============================================================== (1) FindingOut preview fields
def test_lint_finding_out_carries_related_id_and_preview(client_db):
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    _seed_dup_nodes(client_db, bid)
    r = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"})
    assert r.status_code == 200, r.text
    dup = next(f for f in r.json()["findings"] if f["kind"] == "duplicate_node")
    # related_id (the survivor) is no longer dropped, and the preview names are present + clean.
    assert dup["related_id"], "FindingOut dropped related_id (the merge survivor)"
    assert {dup["subject"], dup["related_label"]} == {"Acme", "acme"}


def test_lint_finding_out_orphan_carries_path(client_db):
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    _seed_two_orphans(client_db, bid, prefix="pathg")
    r = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"})
    orphan = next(f for f in r.json()["findings"] if f["kind"] == "orphan_page")
    assert orphan["subject"].endswith(".md")


# =============================================================== (2) per-item prune outcomes
def test_prune_returns_per_item_outcomes(client_db, tmp_path):
    from stoa.api import deps
    from stoa.providers.storage import FilesystemStorage
    from stoa.providers.llm import FakeLLM
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_storage_dep] = lambda: FilesystemStorage(root=str(tmp_path))
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[])
    try:
        bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
        p1, p2 = _seed_two_orphans(client_db, bid, prefix="outg")
        r = client_db.post(f"/brains/{bid}/maintenance", json={
            "kind": "prune",
            "approved": [{"kind": "orphan_page", "target_id": p1}],
        })
        assert r.status_code == 200, r.text
        body = r.json()
        # legacy counts still present + correct
        assert body["applied"] == 1 and body["skipped"] == 1
        # new: per-item outcomes, one per finding, with a reason
        outs = {o["target_id"]: o for o in body["outcomes"]}
        assert outs[p1]["applied"] is True and outs[p1]["reason"] == "applied"
        assert outs[p2]["applied"] is False and outs[p2]["reason"] == "not approved"
    finally:
        app.dependency_overrides.pop(deps.get_storage_dep, None)
        app.dependency_overrides.pop(deps.get_llm_dep, None)


def test_lint_outcomes_absent_or_empty(client_db):
    # lint is read-only → no apply outcomes (the field is present but empty, additive/back-compat).
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    r = client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"})
    assert r.json().get("outcomes", []) == []


# =============================================================== (3) history route
def test_history_returns_recent_jobs_after_runs(client_db):
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    # a lint then a prune both record a MaintenanceJob row
    client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"})
    client_db.post(f"/brains/{bid}/maintenance", json={"kind": "prune", "apply_all": True})
    r = client_db.get(f"/brains/{bid}/maintenance/history")
    assert r.status_code == 200, r.text
    rows = r.json()
    assert isinstance(rows, list) and len(rows) >= 2
    kinds = {row["kind"] for row in rows}
    assert {"lint", "prune"} <= kinds
    # each row exposes the fields the UI shows
    for row in rows:
        assert set(row) >= {"id", "kind", "mode", "status", "applied_changes", "created_at"}
    # newest first
    times = [row["created_at"] for row in rows]
    assert times == sorted(times, reverse=True)


def test_history_empty_for_fresh_brain(client_db):
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    r = client_db.get(f"/brains/{bid}/maintenance/history")
    assert r.status_code == 200
    assert r.json() == []


def test_history_unknown_brain_404(client_db):
    missing = "11111111-1111-1111-1111-111111111111"
    r = client_db.get(f"/brains/{missing}/maintenance/history")
    assert r.status_code == 404


def test_history_limit_caps_rows(client_db):
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    for _ in range(5):
        client_db.post(f"/brains/{bid}/maintenance", json={"kind": "lint"})
    r = client_db.get(f"/brains/{bid}/maintenance/history?limit=3")
    assert r.status_code == 200
    assert len(r.json()) == 3
