import uuid

from stoa.retrieval.vector import vector_search
from stoa.repository import create_brain
from stoa.models import Source, Chunk
from stoa.providers.llm import FakeLLM


def test_vector_search_returns_nearest_chunks_in_scope(db_session):
    llm = FakeLLM(responses=[])
    b = create_brain(db_session, name="Work"); db_session.flush()
    src = Source(brain_id=b.id, title="notes.txt", storage_uri="file://x")
    db_session.add(src); db_session.flush()
    facts = ["Alice joined Acme in 2020", "Bob likes pizza", "The sky is blue"]
    for i, f in enumerate(facts):
        db_session.add(Chunk(brain_id=b.id, source_id=src.id, text=f, ordinal=i,
                             embedding=llm.embed(f)))
    db_session.flush()

    qvec = llm.embed("Alice joined Acme in 2020")  # identical to fact 0 -> distance ~0
    hits = vector_search(db_session, [b.id], qvec, k=2)
    assert len(hits) == 2
    assert hits[0].text == "Alice joined Acme in 2020"
    assert hits[0].source_title == "notes.txt"
    assert hits[0].kind == "chunk"


def test_vector_search_scopes_to_selected_brains(db_session):
    llm = FakeLLM(responses=[])
    b1 = create_brain(db_session, name="B1"); b2 = create_brain(db_session, name="B2")
    db_session.flush()
    for b in (b1, b2):
        s = Source(brain_id=b.id, title="t", storage_uri="file://x"); db_session.add(s); db_session.flush()
        db_session.add(Chunk(brain_id=b.id, source_id=s.id, text=f"fact in {b.name}",
                             ordinal=0, embedding=llm.embed(f"fact in {b.name}")))
    db_session.flush()
    hits = vector_search(db_session, [b1.id], llm.embed("fact in B1"), k=10)
    assert all(h.brain_id == str(b1.id) for h in hits)
