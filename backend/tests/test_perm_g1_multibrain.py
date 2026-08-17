"""Arm-3 cell O4 (P1) — G₁ vector node-seeding × MULTI-BRAIN (2 brains, same embedder).

The existing G₁ suite (`test_retrieval_graph.py`) proves single-brain synonym seeding + a single-brain
no-leak (`test_vector_seeding_never_crosses_brain`). The GAP this closes: a single `LocalPartition`
query over TWO authorized brains pools the seed-chunk embeddings across `brain_ids` (see
`partitions.py`: `select(Chunk.embedding).where(Chunk.brain_id.in_(brain_ids))` → `nodes_for_chunks`),
and each brain has its OWN synonym-referenced entity. Assert brain-scoped correctness:
  * BOTH brains contribute — each brain's synonym node is reached from the pooled seeds;
  * NO cross-brain leak — a THIRD, unauthorized brain's embedding-near node is never seeded even though
    its embedding is identical to one of the pooled seeds (the `nodes_for_chunks` per-brain loop only
    queries `brain_ids`), and the pooling SELECT that feeds it is itself brain-scoped.

FakeLLM hash-embeddings are near-orthogonal for different text (like `test_retrieval_graph.py`), so each
node only matches a pooled seed built from the SAME text; different-topic seeds stay far (dist ≫ 0.25).
"""
import uuid

from sqlalchemy import select

from stoa.config import Settings
from stoa.models import Chunk, Node, Source
from stoa.providers.llm import FakeLLM
from stoa.repository import create_brain
from stoa.retrieval.graph import nodes_for_chunks


def test_multibrain_pooled_seeds_reach_each_brains_synonym_no_unauthorized_leak(db_session):
    llm = FakeLLM(responses=[])
    b1 = create_brain(db_session, name="B1")
    b2 = create_brain(db_session, name="B2")
    b3 = create_brain(db_session, name="B3-unauthorized")
    db_session.flush()

    # b1: "Automobile" referenced only by the synonym "car" in its seed chunk (no substring hit).
    car = Node(brain_id=b1.id, name="Automobile", type="thing",
               embedding=llm.embed("Automobile vehicle"))
    # b2: "Physician" referenced only by the synonym "doctor" in its seed chunk.
    doc = Node(brain_id=b2.id, name="Physician", type="person",
               embedding=llm.embed("Physician clinician"))
    # b3 (NOT in the query): a node embedding-identical to b1's pooled seed — must never be seeded.
    ghost = Node(brain_id=b3.id, name="Automobile", type="thing",
                 embedding=llm.embed("Automobile vehicle"))
    db_session.add_all([car, doc, ghost])
    db_session.flush()

    chunk_texts = ["The car is parked outside.", "The doctor is in."]
    assert "automobile" not in chunk_texts[0].lower()   # synonym only
    assert "physician" not in chunk_texts[1].lower()
    # The pooled seed embeddings a LocalPartition over [b1, b2] would collect (mixed by brain).
    pool = [llm.embed("Automobile vehicle"), llm.embed("Physician clinician")]

    ids = nodes_for_chunks(db_session, [b1.id, b2.id], chunk_texts,
                           chunk_embeddings=pool, settings=Settings(_env_file=None))

    assert car.id in ids, "b1's synonym-referenced entity must be seeded (brain 1 contributes)"
    assert doc.id in ids, "b2's synonym-referenced entity must be seeded (brain 2 contributes)"
    assert ghost.id not in ids, "an unauthorized brain's node must NEVER be seeded (cross-brain leak)"
    assert set(ids) == {car.id, doc.id}, "exactly the two authorized synonym nodes, nothing more"


def test_localpartition_seed_embedding_pool_is_brain_scoped(db_session):
    # The exact pooling SELECT from partitions.py must include ONLY authorized brains' chunks. A chunk
    # in an unauthorized brain (b3) whose id is even passed in `seed_chunk_ids` must be filtered out by
    # the `Chunk.brain_id.in_(brain_ids)` clause — so an unauthorized chunk embedding can never enter
    # the pool that feeds nodes_for_chunks.
    llm = FakeLLM(responses=[])
    b1 = create_brain(db_session, name="B1")
    b3 = create_brain(db_session, name="B3")
    db_session.flush()
    s1 = Source(brain_id=b1.id, title="s1", storage_uri="file://s1")
    s3 = Source(brain_id=b3.id, title="s3", storage_uri="file://s3")
    db_session.add_all([s1, s3])
    db_session.flush()
    c1 = Chunk(brain_id=b1.id, source_id=s1.id, ordinal=0, text="auth chunk",
               embedding=llm.embed("auth chunk"))
    c3 = Chunk(brain_id=b3.id, source_id=s3.id, ordinal=0, text="unauth chunk",
               embedding=llm.embed("unauth chunk"))
    db_session.add_all([c1, c3])
    db_session.flush()

    brain_ids = [b1.id]  # authorized set = b1 only
    # Feed BOTH chunk ids to the exact partitions.py pooling query; the brain_id filter must drop c3.
    rows = db_session.execute(
        select(Chunk.embedding)
        .where(Chunk.brain_id.in_(brain_ids))
        .where(Chunk.id.in_([c1.id, c3.id]))
    ).scalars().all()
    pooled = [list(e) for e in rows if e is not None]
    assert len(pooled) == 1, "only the authorized brain's chunk embedding enters the pool"
    # And it is c1's, not c3's: c1 is near embed('auth chunk'); c3's would be near embed('unauth chunk').
    # pgvector round-trips as float32, so compare at float32 precision (~1e-6), not float64.
    from math import isclose
    assert isclose(pooled[0][0], llm.embed("auth chunk")[0], rel_tol=1e-6)


def test_multibrain_substring_seeding_still_works_per_brain(db_session):
    # Belt-and-suspenders: the additive substring arm still seeds an exact-name node in EACH brain of a
    # multi-brain query (vector seeding never regresses the original signal).
    b1 = create_brain(db_session, name="B1")
    b2 = create_brain(db_session, name="B2")
    db_session.flush()
    alice = Node(brain_id=b1.id, name="Alice", type="person")
    acme = Node(brain_id=b2.id, name="Acme", type="org")
    db_session.add_all([alice, acme])
    db_session.flush()

    ids = nodes_for_chunks(db_session, [b1.id, b2.id],
                           ["Alice joined the team", "Acme is hiring"],
                           chunk_embeddings=[], settings=Settings(_env_file=None))
    assert alice.id in ids and acme.id in ids
