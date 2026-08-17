"""Library search + favorites: type-delineated lexical search across pages/concepts/sources,
brain-scoped + fail-open, and an idempotent favorites toggle keyed on the caller."""
from __future__ import annotations

import uuid as _uuid


def _seed_library(client_db, brain_name="Lib"):
    """A brain with one page, one concept (Node), one source — the three searchable surfaces."""
    from stoa.models import Node, Page, Source
    from stoa.providers.llm import FakeLLM
    llm = FakeLLM(responses=[""])
    b = client_db.post("/brains", json={"name": brain_name}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    page = Page(brain_id=bid, path="entities/bedrock.md", kind="entity",
                body="# Bedrock\n\nAmazon Bedrock notes.", embedding=llm.embed("Bedrock"))
    node = Node(brain_id=bid, name="Bedrock Runtime", type="service", summary="")
    src = Source(brain_id=bid, title="Bedrock pricing report", storage_uri="file://x",
                 status="ingested")
    s.add_all([page, node, src]); s.commit()
    nid = str(node.id); sid = str(src.id); s.close()
    return b, nid, sid


def test_search_returns_type_delineated_results(client_db):
    b, nid, sid = _seed_library(client_db)
    r = client_db.get(f"/brains/{b['id']}/search", params={"q": "bedrock"})
    assert r.status_code == 200
    body = r.json()
    types = {h["type"] for h in body["results"]}
    assert {"page", "concept", "source"} <= types, f"missing a surface: {types}"
    # each hit carries a usable ref + brain scope
    for h in body["results"]:
        assert h["ref"] and h["brain_id"] == b["id"]


def test_search_empty_query_returns_nothing(client_db):
    b, nid, sid = _seed_library(client_db)
    r = client_db.get(f"/brains/{b['id']}/search", params={"q": "  "})
    assert r.status_code == 200 and r.json()["results"] == []


def test_search_short_stopwordish_query_matches_via_ilike(client_db):
    # "AI" reduces to nothing under websearch_to_tsquery on a title, so the ILIKE fallback must catch it.
    from stoa.models import Source
    from stoa.providers.llm import FakeLLM
    b = client_db.post("/brains", json={"name": "S"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    s.add(Source(brain_id=bid, title="AI strategy memo", storage_uri="file://x", status="ingested"))
    s.commit(); s.close()
    r = client_db.get(f"/brains/{b['id']}/search", params={"q": "AI strategy"})
    titles = {h["title"] for h in r.json()["results"]}
    assert "AI strategy memo" in titles


def test_search_scoped_to_brain(client_db):
    # A result from brain A must never appear when searching brain B.
    b1, _, _ = _seed_library(client_db, "One")
    b2 = client_db.post("/brains", json={"name": "Two"}).json()
    r = client_db.get(f"/brains/{b2['id']}/search", params={"q": "bedrock"})
    assert r.json()["results"] == []


def test_search_unknown_brain_404(client_db):
    missing = "11111111-1111-1111-1111-111111111111"
    r = client_db.get(f"/brains/{missing}/search", params={"q": "x"})
    assert r.status_code == 404


def test_favorite_toggle_idempotent(client_db):
    b, nid, sid = _seed_library(client_db)
    # star
    r1 = client_db.post(f"/brains/{b['id']}/favorites",
                        json={"item_type": "source", "item_ref": sid})
    assert r1.status_code == 200 and r1.json()["favorite"] is True
    # listed
    lst = client_db.get(f"/brains/{b['id']}/favorites").json()
    assert any(f["item_ref"] == sid and f["title"] == "Bedrock pricing report" for f in lst)
    # unstar (toggle again)
    r2 = client_db.post(f"/brains/{b['id']}/favorites",
                        json={"item_type": "source", "item_ref": sid})
    assert r2.json()["favorite"] is False
    assert client_db.get(f"/brains/{b['id']}/favorites").json() == []


def test_favorite_bad_item_type_400(client_db):
    b, nid, sid = _seed_library(client_db)
    r = client_db.post(f"/brains/{b['id']}/favorites",
                       json={"item_type": "bogus", "item_ref": sid})
    assert r.status_code == 400


def test_search_reflects_favorite_state(client_db):
    b, nid, sid = _seed_library(client_db)
    client_db.post(f"/brains/{b['id']}/favorites", json={"item_type": "concept", "item_ref": nid})
    r = client_db.get(f"/brains/{b['id']}/search", params={"q": "bedrock"})
    concept = next(h for h in r.json()["results"] if h["type"] == "concept" and h["ref"] == nid)
    assert concept["favorite"] is True
    src = next(h for h in r.json()["results"] if h["type"] == "source")
    assert src["favorite"] is False


def test_favorites_scoped_to_brain(client_db):
    # Starring in brain A doesn't leak into brain B's favorites list.
    b1, nid1, sid1 = _seed_library(client_db, "A")
    b2 = client_db.post("/brains", json={"name": "B"}).json()
    client_db.post(f"/brains/{b1['id']}/favorites", json={"item_type": "source", "item_ref": sid1})
    assert client_db.get(f"/brains/{b2['id']}/favorites").json() == []
