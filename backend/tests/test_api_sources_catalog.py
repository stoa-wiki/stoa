from __future__ import annotations
import uuid as _uuid

def _seed(client_db):
    from stoa.models import Source
    b = client_db.post("/brains", json={"name": "Cat"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    # committed (status=ingested) → in the catalog; a 'review' one → excluded
    s.add(Source(brain_id=bid, title="Design review.txt", storage_uri="file://a",
                 status="ingested", content_type="transcript", description="the april review"))
    s.add(Source(brain_id=bid, title="Draft.pdf", storage_uri="file://b",
                 status="review", content_type="spec", description="wip"))
    s.commit(); s.close()
    return b

def test_catalog_lists_only_committed_with_category_label(client_db):
    b = _seed(client_db)
    r = client_db.get(f"/brains/{b['id']}/sources")
    assert r.status_code == 200
    rows = r.json()
    titles = [x["title"] for x in rows]
    assert "Design review.txt" in titles and "Draft.pdf" not in titles
    row = next(x for x in rows if x["title"] == "Design review.txt")
    assert row["category"] == "Meetings & Transcripts"   # genre 'transcript' → friendly label
    assert row["content_type"] == "transcript"
    assert row["snippet"].startswith("the april review")
    assert row["added_by"] is None                       # none-mode → no uploader
    assert "concept_count" in row and "claim_count" in row

def test_catalog_empty_brain_is_empty_list(client_db):
    b = client_db.post("/brains", json={"name": "Empty"}).json()
    r = client_db.get(f"/brains/{b['id']}/sources")
    assert r.status_code == 200 and r.json() == []

def test_catalog_unknown_genre_maps_to_other(client_db):
    from stoa.models import Source
    b = client_db.post("/brains", json={"name": "G"}).json()
    s = client_db._stoa_session_factory()
    s.add(Source(brain_id=_uuid.UUID(b["id"]), title="X", storage_uri="file://x",
                 status="ingested", content_type="", description="")); s.commit(); s.close()
    r = client_db.get(f"/brains/{b['id']}/sources")
    assert r.json()[0]["category"] == "Other"

def test_catalog_scoped_to_brain(client_db):
    """A read on another brain's catalog never leaks this brain's sources."""
    b1 = _seed(client_db)
    b2 = client_db.post("/brains", json={"name": "Two"}).json()
    r = client_db.get(f"/brains/{b2['id']}/sources")
    assert r.status_code == 200 and r.json() == []   # b2 has no sources; b1's don't leak

def test_catalog_uploader_email_not_leaked_as_name(client_db):
    """Privacy: an uploader with no display_name must NOT expose its raw email as the attribution
    name to a read-only grantee — the fallback is a generic 'member'."""
    from stoa.models import Identity, Source
    b = client_db.post("/brains", json={"name": "P"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    who = Identity(subject="sub-email-only", email="secret@corp.example", display_name="")
    s.add(who); s.flush()
    s.add(Source(brain_id=bid, title="Doc", storage_uri="file://x", status="ingested",
                 content_type="spec", description="d", added_by_id=who.id))
    s.commit(); s.close()
    r = client_db.get(f"/brains/{b['id']}/sources")
    assert r.status_code == 200
    row = r.json()[0]
    assert row["added_by"] is not None
    assert row["added_by"]["name"] == "member"                 # generic label, not the email
    assert "secret@corp.example" not in row["added_by"]["name"]
