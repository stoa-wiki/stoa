"""G₁ vector node-seeding × MULTI-BRAIN × MIXED embedders.

The tension: a `LocalPartition` over brains on DIFFERENT embedders splits the *vector search
arm* by embedder group (`group_brains_by_embedder` → one KNN per group, fused by rank) — because
embeddings from different models live in incomparable vector spaces. But the G₁ *seed step* pools the
seed-chunk embeddings across ALL `brain_ids` and matches every pooled embedding against every brain via
`nodes_for_chunks` — it is NOT gated by embedder group. This cell asserts the BOUNDED safety that was
pre-committed to:
  * recall is not DEGRADED vs single-brain — each brain's own-space synonym node is still seeded;
  * no UNAUTHORIZED cross-brain leak;
  * the mixed grouping IS detected (so the search arm's per-embedder split premise holds).

HONEST LIMIT: FakeLLM's `embed()` ignores the embedder model (same text →
same hash vector, `for_embedder` returns self), so the deterministic fixture CANNOT exercise two
genuinely-incompatible vector spaces — it validates the multi-brain seed LOGIC + the no-leak/no-recall-
loss invariant only. The one behavioural fact it CAN pin (below) is that the seed arm is not embedder-
gated; whether a real cross-space match ever lands within cosine 0.25 is a RUN_EVAL question. That
non-gating is additive-only (can only ADD a seed, never drop one or reach an unauthorized brain), so it
is a bounded edge case, reported as a candidate for a per-embedder-group seed fix — not a product bug.
"""
import uuid

from stoa.config import Settings
from stoa.models import Node
from stoa.providers.llm import FakeLLM
from stoa.repository import create_brain
from stoa.retrieval.graph import nodes_for_chunks
from stoa.retrieval.groups import group_brains_by_embedder


def _brain(session, name, embed_model_id):
    b = create_brain(session, name=name)
    b.embed_model_id = embed_model_id
    session.flush()
    return b


def test_mixed_embedder_grouping_is_detected(db_session):
    # The premise of O5: two brains on different embedders → the search arm splits into 2 groups.
    b1 = _brain(db_session, "B1", "embedder-alpha")
    b2 = _brain(db_session, "B2", "embedder-beta")
    grouping = group_brains_by_embedder(db_session, [b1.id, b2.id])
    assert grouping.is_mixed is True
    assert len(grouping.groups) == 2
    assert {g[0] for g in grouping.groups} == {"embedder-alpha", "embedder-beta"}


def test_mixed_embedder_multibrain_preserves_each_brains_recall_no_leak(db_session):
    # Two brains, DIFFERENT embedders; each has a synonym-referenced node reached by its OWN pooled
    # seed. Mixing embedders must not lose either brain's G₁ recall, and an unauthorized brain's node
    # (identical embedding to a pooled seed) is never seeded.
    llm = FakeLLM(responses=[])
    b1 = _brain(db_session, "B1", "embedder-alpha")
    b2 = _brain(db_session, "B2", "embedder-beta")
    b3 = _brain(db_session, "B3-unauthorized", "embedder-alpha")

    car = Node(brain_id=b1.id, name="Automobile", type="thing",
               embedding=llm.embed("Automobile vehicle"))
    doc = Node(brain_id=b2.id, name="Physician", type="person",
               embedding=llm.embed("Physician clinician"))
    ghost = Node(brain_id=b3.id, name="Physician", type="person",
                 embedding=llm.embed("Physician clinician"))
    db_session.add_all([car, doc, ghost])
    db_session.flush()

    pool = [llm.embed("Automobile vehicle"), llm.embed("Physician clinician")]
    ids = nodes_for_chunks(db_session, [b1.id, b2.id],
                           ["a car", "a doctor"], chunk_embeddings=pool,
                           settings=Settings(_env_file=None))

    # Recall preserved for BOTH brains (compare against the single-brain result for each).
    single_b1 = nodes_for_chunks(db_session, [b1.id], ["a car"],
                                 chunk_embeddings=[llm.embed("Automobile vehicle")],
                                 settings=Settings(_env_file=None))
    single_b2 = nodes_for_chunks(db_session, [b2.id], ["a doctor"],
                                 chunk_embeddings=[llm.embed("Physician clinician")],
                                 settings=Settings(_env_file=None))
    assert car.id in single_b1 and car.id in ids, "mixed-embedder query keeps b1's recall"
    assert doc.id in single_b2 and doc.id in ids, "mixed-embedder query keeps b2's recall"
    assert ghost.id not in ids, "unauthorized brain node never seeded under mixed embedders"


def test_seed_step_is_not_embedder_gated_bounded_additive(db_session):
    """Characterize the current (bounded) behaviour: the G₁ seed step matches a pooled embedding
    against a brain on a DIFFERENT embedder — it does NOT filter the pool by embedder group. With
    genuinely distinct real embedder spaces this cross-match is near-orthogonal noise (rarely within
    cosine 0.25); with FakeLLM's single hash-space we can DEMONSTRATE the non-gating directly: b1's
    pooled seed (built from text T) seeds b2's node (embedded from the SAME text T) even though b2 is
    pinned to a different embedder. Additive-only (never drops a seed, never reaches an unauthorized
    brain) → a reported bounded edge case, candidate for a per-embedder-group seed fix, not a bug."""
    llm = FakeLLM(responses=[])
    b1 = _brain(db_session, "B1", "embedder-alpha")
    b2 = _brain(db_session, "B2", "embedder-beta")
    # b2's node is embedded from text "Widget gadget"; it is a substring-miss for b1's chunk text.
    b2_node = Node(brain_id=b2.id, name="Widget", type="thing", embedding=llm.embed("Widget gadget"))
    db_session.add(b2_node)
    db_session.flush()

    # The pool carries an embedding built from b2's node text but attributed to b1's arm (as the
    # cross-brain pool would). Query BOTH brains. The seed step matches it against b2 regardless of
    # embedder → b2_node IS seeded (the non-gating fact).
    pool = [llm.embed("Widget gadget")]
    ids = nodes_for_chunks(db_session, [b1.id, b2.id], ["something unrelated"],
                           chunk_embeddings=pool, settings=Settings(_env_file=None))
    assert b2_node.id in ids, (
        "current behaviour: the seed step is not embedder-gated (pooled cross-space match). "
        "Bounded/additive — reported as a candidate per-embedder-group seed refinement, not a fix here."
    )
