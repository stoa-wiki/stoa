from __future__ import annotations
import uuid as _uuid

def test_concept_history_endpoint(client_db):
    from stoa.models import Node, Claim, Source
    b = client_db.post("/brains", json={"name": "H"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    src = Source(brain_id=bid, title="Memo.txt", storage_uri="file://x", status="ingested"); s.add(src); s.flush()
    node = Node(brain_id=bid, name="Atlas", type="Project"); s.add(node); s.flush()
    s.add(Claim(brain_id=bid, node_id=node.id, text="Ships Q3", source_id=src.id, status="active"))
    s.commit(); nid = str(node.id); s.close()
    r = client_db.get(f"/brains/{b['id']}/concepts/{nid}/history")
    assert r.status_code == 200
    evs = r.json()
    assert evs and evs[0]["kind"] in {"add", "supersede"}
    assert evs[0]["source_title"] == "Memo.txt" and "added_by" in evs[0]

def test_concept_history_endpoint_exposes_superseded_by_text(client_db):
    """The HistoryEventOut schema surfaces the replacing claim's text so the wiki timeline can show
    'X → replaced by Y' (the superseded_by link made visible)."""
    from stoa.models import Node, Claim
    from datetime import datetime, timezone
    b = client_db.post("/brains", json={"name": "HS"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    node = Node(brain_id=bid, name="Atlas", type="Project"); s.add(node); s.flush()
    newer = Claim(brain_id=bid, node_id=node.id, text="Ships Q3", status="active"); s.add(newer); s.flush()
    s.add(Claim(brain_id=bid, node_id=node.id, text="Ships Q2", status="superseded",
                superseded_at=datetime(2026, 6, 1, tzinfo=timezone.utc), superseded_by=newer.id))
    s.commit(); nid = str(node.id); s.close()
    evs = client_db.get(f"/brains/{b['id']}/concepts/{nid}/history").json()
    sup = next(e for e in evs if e["kind"] == "supersede")
    assert sup["superseded_by_text"] == "Ships Q3"


def test_concept_history_cross_brain_404(client_db):
    from stoa.models import Node
    b1 = client_db.post("/brains", json={"name": "One"}).json()
    s = client_db._stoa_session_factory()
    node = Node(brain_id=_uuid.UUID(b1["id"]), name="X", type="Concept"); s.add(node); s.commit(); nid = str(node.id); s.close()
    b2 = client_db.post("/brains", json={"name": "Two"}).json()
    assert client_db.get(f"/brains/{b2['id']}/concepts/{nid}/history").status_code == 404

def test_concept_history_empty_node(client_db):
    from stoa.models import Node
    b = client_db.post("/brains", json={"name": "E"}).json()
    s = client_db._stoa_session_factory()
    node = Node(brain_id=_uuid.UUID(b["id"]), name="Bare", type="Concept"); s.add(node); s.commit(); nid = str(node.id); s.close()
    r = client_db.get(f"/brains/{b['id']}/concepts/{nid}/history")
    assert r.status_code == 200 and r.json() == []
