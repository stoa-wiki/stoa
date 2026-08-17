from __future__ import annotations
import uuid as _uuid

def _seed(client_db):
    from stoa.models import Node, Edge, Claim, Source
    b = client_db.post("/brains", json={"name": "D"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    src = Source(brain_id=bid, title="Spec.pdf", storage_uri="file://x", status="ingested", content_type="spec"); s.add(src); s.flush()
    atlas = Node(brain_id=bid, name="Atlas", type="Project", aliases=["the engine"], summary="sync engine")
    crdt = Node(brain_id=bid, name="CRDT", type="Concept"); s.add_all([atlas, crdt]); s.flush()
    s.add(Claim(brain_id=bid, node_id=atlas.id, text="Ships Q3", source_id=src.id, status="active"))
    s.add(Edge(brain_id=bid, src_node_id=atlas.id, dst_node_id=crdt.id, relation="merges edits with", source_id=src.id))
    s.add(Edge(brain_id=bid, src_node_id=crdt.id, dst_node_id=atlas.id, relation="powers", source_id=src.id))  # backlink
    s.commit(); nid = str(atlas.id); s.close()
    return b, nid

def test_concept_detail_shape(client_db):
    b, nid = _seed(client_db)
    r = client_db.get(f"/brains/{b['id']}/concepts/{nid}")
    assert r.status_code == 200
    d = r.json()
    assert d["name"] == "Atlas" and d["type"] == "Project" and "the engine" in d["aliases"]
    assert d["summary"] == "sync engine"
    assert d["key_claims"] and d["key_claims"][0]["text"] == "Ships Q3"
    assert d["key_claims"][0]["source_title"] == "Spec.pdf"
    rel = d["related"][0]
    assert rel["name"] == "CRDT" and rel["relation"] == "merges edits with"   # labeled relationship
    assert any(bl["name"] == "CRDT" and bl["relation"] == "powers" for bl in d["backlinks"])
    assert d["built_from"][0]["title"] == "Spec.pdf"
    assert d["page_path"] == "entities/atlas.md"

def test_concept_detail_only_active_claims(client_db):
    from stoa.models import Node, Claim
    b = client_db.post("/brains", json={"name": "AC"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    n = Node(brain_id=bid, name="N", type="Concept"); s.add(n); s.flush()
    s.add(Claim(brain_id=bid, node_id=n.id, text="live", status="active"))
    s.add(Claim(brain_id=bid, node_id=n.id, text="dead", status="superseded"))
    s.commit(); nid = str(n.id); s.close()
    d = client_db.get(f"/brains/{b['id']}/concepts/{nid}").json()
    texts = [c["text"] for c in d["key_claims"]]
    assert "live" in texts and "dead" not in texts   # facts card shows ACTIVE claims only

def test_concept_detail_unknown_404(client_db):
    b, _ = _seed(client_db)
    assert client_db.get(f"/brains/{b['id']}/concepts/{_uuid.uuid4()}").status_code == 404

def test_concept_detail_cross_brain_404(client_db):
    b1, nid = _seed(client_db)
    b2 = client_db.post("/brains", json={"name": "Other"}).json()
    assert client_db.get(f"/brains/{b2['id']}/concepts/{nid}").status_code == 404

def test_concept_detail_zero_claim_node_ok(client_db):
    from stoa.models import Node
    b = client_db.post("/brains", json={"name": "Z"}).json()
    s = client_db._stoa_session_factory()
    n = Node(brain_id=_uuid.UUID(b["id"]), name="Lonely", type="Concept"); s.add(n); s.commit(); nid = str(n.id); s.close()
    d = client_db.get(f"/brains/{b['id']}/concepts/{nid}").json()
    assert d["key_claims"] == [] and d["related"] == [] and d["backlinks"] == [] and d["built_from"] == []

def test_concept_detail_exposes_source_quote_verified_and_ordinal(client_db):
    """The facts card surfaces each claim's verbatim `source_quote`, its
    faithfulness verdict (`source_verified`), and the passage ordinal (`passage_ordinal`) that
    drives the #passage-{ordinal} deep-link back to the exact chunk."""
    from stoa.models import Node, Claim, Source, Chunk
    b = client_db.post("/brains", json={"name": "Q"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    src = Source(brain_id=bid, title="Spec.pdf", storage_uri="file://x", status="ingested"); s.add(src); s.flush()
    ch = Chunk(brain_id=bid, source_id=src.id, text="…the launch is targeted for Q3…", ordinal=4); s.add(ch); s.flush()
    n = Node(brain_id=bid, name="Atlas", type="Project"); s.add(n); s.flush()
    s.add(Claim(brain_id=bid, node_id=n.id, text="Ships Q3", source_id=src.id, status="active",
                chunk_id=ch.id, source_quote="the launch is targeted for Q3", source_verified=True))
    s.commit(); nid = str(n.id); s.close()
    k = client_db.get(f"/brains/{b['id']}/concepts/{nid}").json()["key_claims"][0]
    assert k["source_quote"] == "the launch is targeted for Q3"
    assert k["source_verified"] is True
    assert k["passage_ordinal"] == 4   # → the #passage-4 anchor in the source deep-link


def test_concept_detail_flags_unverified_claim(client_db):
    """A claim whose quote could NOT be located (source_verified False = likely fabrication) is
    surfaced as such — never silently dropped or trusted. No chunk → no passage anchor."""
    from stoa.models import Node, Claim
    b = client_db.post("/brains", json={"name": "U"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    n = Node(brain_id=bid, name="N", type="Concept"); s.add(n); s.flush()
    s.add(Claim(brain_id=bid, node_id=n.id, text="unlocatable fact", status="active",
                source_verified=False))
    s.commit(); nid = str(n.id); s.close()
    k = client_db.get(f"/brains/{b['id']}/concepts/{nid}").json()["key_claims"][0]
    assert k["source_verified"] is False
    assert k["passage_ordinal"] is None


def test_concept_detail_legacy_claim_defaults_verified(client_db):
    """A legacy claim (predating the faithfulness gate; source_verified NULL) is reported verified —
    it predates the gate and must never be flagged 'not verified'."""
    from sqlalchemy import text as _sql
    from stoa.models import Node, Claim
    b = client_db.post("/brains", json={"name": "L"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    n = Node(brain_id=bid, name="N", type="Concept"); s.add(n); s.flush()
    c = Claim(brain_id=bid, node_id=n.id, text="legacy", status="active"); s.add(c); s.flush()
    # Force the pre-gate NULL state a legacy row would have (server_default fills true otherwise).
    s.execute(_sql("UPDATE claims SET source_verified = NULL WHERE id = :i"), {"i": str(c.id)})
    s.commit(); nid = str(n.id); s.close()
    k = client_db.get(f"/brains/{b['id']}/concepts/{nid}").json()["key_claims"][0]
    assert k["source_verified"] is True   # NULL → verified (predates the gate)


def test_concept_detail_exposes_valid_time(client_db):
    """Bitemporal-lite: the facts card surfaces each claim's real-world
    validity interval — valid_from / valid_to / valid_precision — so a user sees time-scoped facts
    as coexisting over time rather than as contradictions."""
    from datetime import datetime, timezone
    from stoa.models import Node, Claim
    b = client_db.post("/brains", json={"name": "VT"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    n = Node(brain_id=bid, name="Acme CEO", type="Role"); s.add(n); s.flush()
    s.add(Claim(brain_id=bid, node_id=n.id, text="Jane Doe is CEO", status="active",
                valid_from=datetime(2018, 1, 1, tzinfo=timezone.utc),
                valid_to=datetime(2022, 1, 1, tzinfo=timezone.utc),
                valid_precision="year"))
    s.commit(); nid = str(n.id); s.close()
    k = client_db.get(f"/brains/{b['id']}/concepts/{nid}").json()["key_claims"][0]
    assert k["valid_from"].startswith("2018")
    assert k["valid_to"].startswith("2022")
    assert k["valid_precision"] == "year"


def test_concept_detail_undated_claim_has_null_valid_time(client_db):
    """The vast majority of claims carry no explicit real-world date → all three valid-time fields
    are null (nothing to render; byte-identical to before Feature C)."""
    from stoa.models import Node, Claim
    b = client_db.post("/brains", json={"name": "ND"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    n = Node(brain_id=bid, name="N", type="Concept"); s.add(n); s.flush()
    s.add(Claim(brain_id=bid, node_id=n.id, text="undated fact", status="active"))
    s.commit(); nid = str(n.id); s.close()
    k = client_db.get(f"/brains/{b['id']}/concepts/{nid}").json()["key_claims"][0]
    assert k["valid_from"] is None and k["valid_to"] is None and k["valid_precision"] is None


def test_concept_detail_foreign_source_filtered(client_db):
    """Defense-in-depth: a Source living in a DIFFERENT brain (constructed directly, bypassing
    ingest) referenced by an in-brain claim must never surface its title — the Source lookup is
    scoped to the request brain, so built_from stays empty and the claim's source_title is None."""
    from stoa.models import Node, Claim, Source
    bA = client_db.post("/brains", json={"name": "A"}).json()
    bB = client_db.post("/brains", json={"name": "B"}).json()
    bidA, bidB = _uuid.UUID(bA["id"]), _uuid.UUID(bB["id"])
    s = client_db._stoa_session_factory()
    foreign = Source(brain_id=bidB, title="FOREIGN SECRET", storage_uri="file://y", status="ingested")
    s.add(foreign); s.flush()
    n = Node(brain_id=bidA, name="N", type="Concept"); s.add(n); s.flush()
    s.add(Claim(brain_id=bidA, node_id=n.id, text="fact", source_id=foreign.id, status="active"))
    s.commit(); nid = str(n.id); s.close()
    d = client_db.get(f"/brains/{bA['id']}/concepts/{nid}").json()
    assert d["built_from"] == []                              # foreign source not resolved
    assert d["key_claims"][0]["source_title"] is None         # its title never surfaces
    assert not any("FOREIGN SECRET" in str(v) for v in d.values())
