from stoa.ingest.resolve import node_vector_candidates
from stoa.repository import create_brain
from stoa.models import Node
from stoa.providers.llm import FakeLLM


def test_node_vector_candidates_returns_nearest_within_distance(db_session):
    # FakeLLM hash-embeddings are near-orthogonal for different text, so build proximity
    # deliberately: an existing node embedded with the SAME text the query embeds -> distance ~0.
    llm = FakeLLM(responses=[])
    b = create_brain(db_session, name="B"); db_session.flush()
    sn = Node(brain_id=b.id, name="Globex", type="org",
              embedding=llm.embed("Globex "))
    pizza = Node(brain_id=b.id, name="Pizza", type="concept",
                 embedding=llm.embed("Pizza"))
    db_session.add_all([sn, pizza]); db_session.flush()

    qvec = llm.embed("Globex ")  # identical to the Globex node -> ~0 distance
    cands = node_vector_candidates(db_session, b.id, qvec, k=5, max_distance=0.25)
    assert [c.name for c in cands] == ["Globex"]      # pizza excluded by max_distance
    assert cands[0].node_id == sn.id
    assert cands[0].score < 0.01


def test_node_vector_candidates_excludes_above_max_distance(db_session):
    llm = FakeLLM(responses=[])
    b = create_brain(db_session, name="B"); db_session.flush()
    db_session.add(Node(brain_id=b.id, name="Pizza", type="concept",
                        embedding=llm.embed("Pizza"))); db_session.flush()

    qvec = llm.embed("a totally unrelated query string")
    cands = node_vector_candidates(db_session, b.id, qvec, k=5, max_distance=0.10)
    assert cands == []


def test_node_vector_candidates_scopes_to_brain_and_skips_null_embeddings(db_session):
    llm = FakeLLM(responses=[])
    b1 = create_brain(db_session, name="B1"); b2 = create_brain(db_session, name="B2")
    db_session.flush()
    # same text in another brain must NOT match; a null-embedding node is skipped
    db_session.add(Node(brain_id=b2.id, name="Globex", type="org",
                        embedding=llm.embed("Globex ")))
    db_session.add(Node(brain_id=b1.id, name="NoVec", type="org", embedding=None))
    db_session.flush()

    qvec = llm.embed("Globex ")
    cands = node_vector_candidates(db_session, b1.id, qvec, k=5, max_distance=0.25)
    assert cands == []
