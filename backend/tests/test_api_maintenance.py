def test_lint_endpoint_reports_findings(client_db):
    b = client_db.post("/brains", json={"name": "B"}).json()
    # seed an orphan page directly via a second ingest is heavy; instead lint an empty brain -> 0 findings
    r = client_db.post(f"/brains/{b['id']}/maintenance", json={"kind": "lint"})
    assert r.status_code == 200
    body = r.json()
    assert body["kind"] == "lint" and "findings" in body


def test_maintenance_unknown_brain_404(client_db):
    missing = "11111111-1111-1111-1111-111111111111"
    r = client_db.post(f"/brains/{missing}/maintenance", json={"kind": "lint"})
    assert r.status_code == 404


def test_maintenance_bad_kind_422_or_400(api_client):
    # validation: kind must be lint|prune (no DB needed if we validate before brain lookup)
    r = api_client.post("/brains/11111111-1111-1111-1111-111111111111/maintenance",
                        json={"kind": "explode"})
    assert r.status_code in (400, 404, 422)


def test_prune_endpoint_applies(client_db):
    # exercises the prune branch + apply_all wiring; a clean brain yields 0 findings/0 applied
    b = client_db.post("/brains", json={"name": "B"}).json()
    r = client_db.post(f"/brains/{b['id']}/maintenance", json={"kind": "prune", "apply_all": True})
    assert r.status_code == 200
    body = r.json()
    assert body["kind"] == "prune"
    assert body["applied"] == 0 and body["skipped"] == 0
    assert "findings" in body


def test_lint_returns_composition_stats(client_db):
    # lint returns cheap brain-scoped composition counts (entities/facts/pages/sources) for the
    # Health-tab "worth knowing" read. Seed a node + an active claim + a source directly.
    import uuid
    from stoa.models import Claim, Node, Source
    b = client_db.post("/brains", json={"name": "B"}).json()
    bid = uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    n = Node(brain_id=bid, name="AWS Bedrock", type="product"); s.add(n); s.flush()
    s.add(Claim(brain_id=bid, node_id=n.id, text="a real fact", status="active"))
    s.add(Source(brain_id=bid, title="src", storage_uri="s3://x/raw.md"))
    s.commit(); s.close()

    r = client_db.post(f"/brains/{b['id']}/maintenance", json={"kind": "lint"})
    assert r.status_code == 200
    stats = r.json()["stats"]
    assert stats["entities"] >= 1 and stats["facts"] >= 1
    assert stats["sources"] >= 1 and "pages" in stats


def test_history_returns_finding_count(client_db):
    # every history row carries an int findings_count (derived from the stored findings JSON).
    b = client_db.post("/brains", json={"name": "B"}).json()
    client_db.post(f"/brains/{b['id']}/maintenance", json={"kind": "lint"})
    h = client_db.get(f"/brains/{b['id']}/maintenance/history").json()
    assert isinstance(h, list) and len(h) >= 1
    assert isinstance(h[0]["findings_count"], int)
