import json

from stoa.config import Settings
from stoa.ingest.pipeline import ingest
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.providers.document import MarkItDownConverter
from stoa.repository import create_brain
from stoa.models import Node, Claim, Edge, Page


def _ingest(session, brain_id, tmp, llm_responses, text, note="notes"):
    # Pre-filter OFF: these reingest tests use the non-semantic hash embedder and script the LLM's
    # CONTRADICTS verdict to exercise supersession end-to-end; the exhaustive check keeps that intent.
    # (The G2 contradiction pre-filter itself is covered in test_ingest_reconcile.py.)
    settings = Settings(_env_file=None, storage_fs_root=str(tmp),
                        reconcile_contradiction_prefilter=False)
    return ingest(session=session, settings=settings,
                  storage=FilesystemStorage(root=str(tmp)),
                  converter=MarkItDownConverter(), llm=FakeLLM(responses=llm_responses),
                  brain_id=brain_id, filename="src.txt", raw_bytes=text.encode(),
                  context_note=note, description="seed desc", denoise=False, mode="auto")


def _extract(entities, rels, claims):
    return json.dumps({"entities": entities, "relationships": rels, "claims": claims})


def test_reingest_updates_entity_does_not_duplicate_pages(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()

    # first source: Alice works_at Acme, joined 2020
    _ingest(db_session, b.id, tmp_path,
            [_extract([{"name": "Alice", "type": "person", "summary": "Engineer"},
                       {"name": "Acme", "type": "org", "summary": ""}],
                      [{"source": "Alice", "target": "Acme", "relation": "works_at"}],
                      [{"entity": "Alice", "text": "Joined Acme in 2020"}])],
            "Alice joined Acme in 2020.")
    db_session.flush()

    # second source: NEW fact about the SAME Alice
    _ingest(db_session, b.id, tmp_path,
            [_extract([{"name": "Alice", "type": "person", "summary": ""}],
                      [],
                      [{"entity": "Alice", "text": "Leads the data team"}])],
            "Alice leads the data team.")
    db_session.flush()

    # ONE Alice node (entity resolution), ONE alice page (upsert)
    assert db_session.query(Node).filter_by(brain_id=b.id, name="Alice").count() == 1
    alice_pages = db_session.query(Page).filter_by(brain_id=b.id, path="entities/alice.md").all()
    assert len(alice_pages) == 1
    # the page reflects BOTH facts (accumulated), not just the latest source
    body = alice_pages[0].body
    assert "Joined Acme in 2020" in body
    assert "Leads the data team" in body


def test_supersede_sets_superseded_at_and_new_claims_get_created_at(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    # source 1: Alice based in NYC
    _ingest(db_session, b.id, tmp_path,
            [_extract([{"name": "Alice", "type": "person", "summary": ""}],
                      [], [{"entity": "Alice", "text": "Alice is based in NYC"}])],
            "Alice is based in NYC.")
    db_session.flush()
    alice = db_session.query(Node).filter_by(brain_id=b.id, name="Alice").one()
    first = db_session.query(Claim).filter_by(node_id=alice.id).one()
    assert first.created_at is not None        # server default populated
    assert first.superseded_at is None

    # source 2: contradicting fact. FakeLLM returns the extraction first, then CONTRADICTS
    # for the contradiction check against the existing claim.
    _ingest(db_session, b.id, tmp_path,
            [_extract([{"name": "Alice", "type": "person", "summary": ""}],
                      [], [{"entity": "Alice", "text": "Alice is based in London"}]),
             "CONTRADICTS"],
            "Alice moved to London.")
    db_session.flush()

    claims = {c.text: c for c in db_session.query(Claim).filter_by(node_id=alice.id).all()}
    old = claims["Alice is based in NYC"]
    new = claims["Alice is based in London"]
    assert old.status == "superseded" and old.superseded_at is not None
    assert new.status == "active" and new.created_at is not None
    assert new.contradicts == old.id
    # parity with the maintenance path: the older claim links forward to the NEWER one that replaced it
    assert old.superseded_by == new.id


def test_reingest_does_not_duplicate_identical_edges(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    payload = _extract([{"name": "Alice", "type": "person", "summary": ""},
                        {"name": "Acme", "type": "org", "summary": ""}],
                       [{"source": "Alice", "target": "Acme", "relation": "works_at"}],
                       [])
    _ingest(db_session, b.id, tmp_path, [payload], "Alice works at Acme.")
    db_session.flush()
    _ingest(db_session, b.id, tmp_path, [payload], "Alice works at Acme. (again)")
    db_session.flush()

    # identical works_at edge must not be duplicated
    edges = db_session.query(Edge).filter_by(brain_id=b.id, relation="works_at").all()
    assert len(edges) == 1
