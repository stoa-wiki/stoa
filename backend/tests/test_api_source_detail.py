"""Deep-link resolution: GET /brains/{id}/sources/{source_id}.

The ask response's `stoa_url` is `https://<origin>/brains/{id}/sources/{sid}#passage-{n}`. For the
"view in stoa" hotlink to actually open the source in-app, the SPA needs a real endpoint serving that
source's denoised text + its passages (chunks, ordinal-keyed so `#passage-{n}` can scroll/highlight).
Visibility-scoped: a caller can only read a source in a brain they can see; a source in another brain
(or under a mismatched brain in the path) is 404 — the deep-link can't cross a tenant boundary.
"""
from __future__ import annotations

import uuid as _uuid


def _seed_source(client_db, brain_name="Src"):
    from stoa.models import Chunk, Source
    from stoa.providers.llm import FakeLLM
    llm = FakeLLM(responses=[""])
    b = client_db.post("/brains", json={"name": brain_name}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    src = Source(brain_id=bid, title="Q3 launch memo", storage_uri="file://x", status="ingested",
                 content_type="spec", description="the plan")
    s.add(src); s.flush()
    for i, txt in enumerate(["First passage about pricing.", "Second passage about GBX."]):
        s.add(Chunk(brain_id=bid, source_id=src.id, text=txt, ordinal=i, embedding=llm.embed(txt)))
    s.commit()
    sid = str(src.id); s.close()
    return b, sid


def test_source_detail_returns_metadata_and_passages(client_db):
    b, sid = _seed_source(client_db)
    r = client_db.get(f"/brains/{b['id']}/sources/{sid}")
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == sid
    assert body["title"] == "Q3 launch memo"
    assert body["content_type"] == "spec"
    # passages carry the ordinal (the #passage-{n} anchor target) + text, in order
    assert [p["ordinal"] for p in body["passages"]] == [0, 1]
    assert body["passages"][0]["text"].startswith("First passage")


def test_source_detail_unknown_source_404(client_db):
    b, _ = _seed_source(client_db)
    r = client_db.get(f"/brains/{b['id']}/sources/{_uuid.uuid4()}")
    assert r.status_code == 404


def test_source_detail_scoped_to_brain(client_db):
    """A source id under a DIFFERENT brain's path is 404 — never a cross-brain leak."""
    b1, sid = _seed_source(client_db, "One")
    b2 = client_db.post("/brains", json={"name": "Two"}).json()
    r = client_db.get(f"/brains/{b2['id']}/sources/{sid}")
    assert r.status_code == 404
