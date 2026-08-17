from __future__ import annotations
import uuid as _uuid

def test_history_events_structured_and_ordered(client_db):
    from stoa.models import Node, Claim, Edge, Source
    from stoa.ingest.history import history_events
    b = client_db.post("/brains", json={"name": "H"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    src = Source(brain_id=bid, title="Memo.txt", storage_uri="file://x", status="ingested"); s.add(src); s.flush()
    node = Node(brain_id=bid, name="Atlas", type="Project"); s.add(node); s.flush()
    other = Node(brain_id=bid, name="CRDT", type="Concept"); s.add(other); s.flush()
    s.add(Claim(brain_id=bid, node_id=node.id, text="Ships in Q3", source_id=src.id, status="active"))
    s.add(Edge(brain_id=bid, src_node_id=node.id, dst_node_id=other.id, relation="merges edits with", source_id=src.id))
    s.commit()
    events = history_events(s, node.id)
    s.close()
    assert events, "expected claim-added + relation-added events"
    kinds = {e["kind"] for e in events}
    assert kinds <= {"add", "supersede"}          # ONLY real kinds
    e = events[0]
    assert set(e) >= {"kind", "text", "at", "source_id", "source_title", "added_by"}
    assert e["source_id"] == str(src.id) and e["source_title"] == "Memo.txt"
    assert e["added_by"] is None                   # no uploader set → None (not missing)

def test_history_supersede_event(client_db):
    from stoa.models import Node, Claim, Source
    from stoa.ingest.history import history_events
    from datetime import datetime, timezone
    b = client_db.post("/brains", json={"name": "H2"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    src = Source(brain_id=bid, title="Doc", storage_uri="file://x", status="ingested"); s.add(src); s.flush()
    node = Node(brain_id=bid, name="N", type="Concept"); s.add(node); s.flush()
    s.add(Claim(brain_id=bid, node_id=node.id, text="old fact", source_id=src.id, status="superseded",
                superseded_at=datetime(2026, 6, 1, tzinfo=timezone.utc)))
    s.commit()
    events = history_events(s, node.id); s.close()
    assert any(e["kind"] == "supersede" for e in events)

def test_history_supersede_names_the_replacement(client_db):
    """superseded_by → the supersede event also carries the REPLACING claim's text (cheap lookup off
    the already-loaded same-node claims), so the timeline says WHAT the retired fact was replaced by,
    not merely that it was retired."""
    from stoa.models import Node, Claim
    from stoa.ingest.history import history_events
    from datetime import datetime, timezone
    b = client_db.post("/brains", json={"name": "H3"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    node = Node(brain_id=bid, name="N", type="Concept"); s.add(node); s.flush()
    newer = Claim(brain_id=bid, node_id=node.id, text="ships Q3", status="active"); s.add(newer); s.flush()
    s.add(Claim(brain_id=bid, node_id=node.id, text="ships Q2", status="superseded",
                superseded_at=datetime(2026, 6, 1, tzinfo=timezone.utc), superseded_by=newer.id))
    s.commit()
    events = history_events(s, node.id); s.close()
    sup = next(e for e in events if e["kind"] == "supersede")
    assert sup["text"] == "ships Q2"                    # the retired claim's text (unchanged)
    assert sup["superseded_by_text"] == "ships Q3"      # NEW: what replaced it


def test_history_supersede_legacy_row_has_no_replacement(client_db):
    """A superseded claim with NO superseded_by (a legacy pre-attribution row) leaves
    superseded_by_text None — the event renders exactly as it does today (graceful degradation)."""
    from stoa.models import Node, Claim
    from stoa.ingest.history import history_events
    from datetime import datetime, timezone
    b = client_db.post("/brains", json={"name": "H4"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    node = Node(brain_id=bid, name="N", type="Concept"); s.add(node); s.flush()
    s.add(Claim(brain_id=bid, node_id=node.id, text="old fact", status="superseded",
                superseded_at=datetime(2026, 6, 1, tzinfo=timezone.utc)))
    s.commit()
    events = history_events(s, node.id); s.close()
    sup = next(e for e in events if e["kind"] == "supersede")
    assert sup["superseded_by_text"] is None


def test_history_add_events_have_null_replacement(client_db):
    # An "add" event never carries a replacement (shape consistency — the field is present + None).
    from stoa.models import Node, Claim
    from stoa.ingest.history import history_events
    b = client_db.post("/brains", json={"name": "H5"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    node = Node(brain_id=bid, name="N", type="Concept"); s.add(node); s.flush()
    s.add(Claim(brain_id=bid, node_id=node.id, text="a fact", status="active"))
    s.commit()
    events = history_events(s, node.id); s.close()
    add = next(e for e in events if e["kind"] == "add")
    assert add.get("superseded_by_text") is None


def test_history_empty_for_bare_node(client_db):
    from stoa.models import Node
    from stoa.ingest.history import history_events
    b = client_db.post("/brains", json={"name": "E"}).json()
    s = client_db._stoa_session_factory()
    node = Node(brain_id=_uuid.UUID(b["id"]), name="Bare", type="Concept"); s.add(node); s.commit()
    events = history_events(s, node.id); s.close()
    assert events == []

def test_history_uploader_email_not_leaked_as_name(client_db):
    """Privacy: an uploader with no display_name must NOT surface its raw email as the added_by
    name — the fallback is a generic 'member'."""
    from stoa.models import Node, Claim, Source, Identity
    from stoa.ingest.history import history_events
    b = client_db.post("/brains", json={"name": "HP"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    who = Identity(subject="sub-hist-email", email="secret@corp.example", display_name=""); s.add(who); s.flush()
    src = Source(brain_id=bid, title="Memo.txt", storage_uri="file://x", status="ingested",
                 added_by_id=who.id); s.add(src); s.flush()
    node = Node(brain_id=bid, name="N", type="Concept"); s.add(node); s.flush()
    s.add(Claim(brain_id=bid, node_id=node.id, text="fact", source_id=src.id, status="active"))
    s.commit()
    events = history_events(s, node.id); s.close()
    ab = events[0]["added_by"]
    assert ab is not None and ab["name"] == "member"           # generic label, not the email
    assert "secret@corp.example" not in ab["name"]

def test_history_source_filtered_by_brain_id(client_db):
    """Defense-in-depth: when brain_id is passed, a Source that belongs to a DIFFERENT brain
    (constructed directly, bypassing ingest) is not resolved — its title never surfaces."""
    from stoa.models import Node, Claim, Source
    from stoa.ingest.history import history_events
    bA = client_db.post("/brains", json={"name": "A"}).json()
    bB = client_db.post("/brains", json={"name": "B"}).json()
    bidA, bidB = _uuid.UUID(bA["id"]), _uuid.UUID(bB["id"])
    s = client_db._stoa_session_factory()
    # A source living in brain B, but referenced by a claim in brain A (the FK-only path would leak it).
    foreign = Source(brain_id=bidB, title="FOREIGN SECRET", storage_uri="file://y", status="ingested")
    s.add(foreign); s.flush()
    node = Node(brain_id=bidA, name="N", type="Concept"); s.add(node); s.flush()
    s.add(Claim(brain_id=bidA, node_id=node.id, text="fact", source_id=foreign.id, status="active"))
    s.commit()
    scoped = history_events(s, node.id, brain_id=bidA)
    unscoped = history_events(s, node.id); s.close()
    # Scoped: the cross-brain source title is filtered out (None). Unscoped (FK-only) still resolves it.
    assert scoped and scoped[0]["source_title"] is None
    assert unscoped[0]["source_title"] == "FOREIGN SECRET"
