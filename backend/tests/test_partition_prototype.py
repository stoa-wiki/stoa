"""Partition-seam PROTOTYPE equivalence (the one-way-door de-risk).

Proves the LOCKED partition interface shape works BEFORE we commit the public signature:

  * `LocalPartition(session, brain_ids, llm, settings).retrieve(q)` returns a self-contained,
    enriched `RetrievalContribution` (ranked seeds WITH text + provenance + its OWN graph context).
  * `fuse_contributions([...])` RRF-fuses across partitions BY RANK and synthesizes the SAME
    `Retrieval` shape today's single-session `pipeline.retrieve()` returns — with NO session.

Two equivalence claims:
  1. ONE partition over all brain_ids  ==  baseline, EXACT (order-identical citations). This is the
     OSS default the partition seam extracts to (partitions=None → one local partition → byte-identical).
  2. TWO partitions (one per brain), RRF-fused  ==  baseline, as a SET (same surviving cited
     sources; rank ties tolerated), with BOTH brains represented and BOTH brains' graph concepts
     merged into the fused context.

DB-backed (skips cleanly without Postgres, via the db_session fixture).
"""
from __future__ import annotations

from stoa.config import Settings
from stoa.models import Chunk, Claim, Edge, Node, Source
from stoa.providers.llm import FakeLLM
from stoa.repository import create_brain
from stoa.retrieval.groups import rrf_merge
from stoa.retrieval.partitions import LocalPartition, RetrievalContribution, fuse_contributions
from stoa.retrieval.pipeline import retrieve

QUESTION = "Which datastore does each platform rely on for its records?"


def _seed_brain(session, *, name: str, prefix: str) -> object:
    """A brain with two embedded sources/chunks + a two-node graph (one intra-brain edge + claims),
    so the vector arm seeds real chunks AND the per-partition graph walk has something to traverse.
    `prefix` keeps each brain's content/entities distinct so we can prove BOTH are represented."""
    b = create_brain(session, name=name, embed_model_id="fake-embedding", embed_dim=None)
    session.flush()
    embed = FakeLLM(responses=[]).embed
    spec = Source(brain_id=b.id, title=f"{prefix}-spec", storage_uri=f"mem://{prefix}/spec")
    runbook = Source(brain_id=b.id, title=f"{prefix}-runbook", storage_uri=f"mem://{prefix}/run")
    session.add_all([spec, runbook])
    session.flush()
    c1_text = f"{prefix} platform stores its system of record in {prefix}-DB durable storage."
    c2_text = f"The {prefix} runbook describes restoring {prefix}-DB from a nightly snapshot."
    session.add_all([
        Chunk(brain_id=b.id, source_id=spec.id, ordinal=0, text=c1_text, embedding=embed(c1_text)),
        Chunk(brain_id=b.id, source_id=runbook.id, ordinal=0, text=c2_text, embedding=embed(c2_text)),
    ])
    platform = Node(brain_id=b.id, name=f"{prefix} platform")
    datastore = Node(brain_id=b.id, name=f"{prefix}-DB")
    session.add_all([platform, datastore])
    session.flush()
    session.add(Edge(brain_id=b.id, src_node_id=platform.id, dst_node_id=datastore.id,
                     relation="stores_data_in"))
    session.add(Claim(brain_id=b.id, node_id=datastore.id, text=f"{prefix}-DB is the record store",
                      source_id=spec.id, status="active"))
    session.flush()
    return b


def _seed_brain_bulk(session, *, name: str, prefix: str, n: int) -> object:
    """A brain with ONE source holding `n` embedded chunks (no graph) — used to drive the seed pool
    ABOVE seed_k so truncation actually bites (the regime where the boundary is not byte-identical)."""
    b = create_brain(session, name=name, embed_model_id="fake-embedding", embed_dim=None)
    session.flush()
    embed = FakeLLM(responses=[]).embed
    src = Source(brain_id=b.id, title=f"{prefix}-doc", storage_uri=f"mem://{prefix}")
    session.add(src)
    session.flush()
    for i in range(n):
        t = f"{prefix} fact {i}: the datastore keeps records durable and consistent across {i} zones"
        session.add(Chunk(brain_id=b.id, source_id=src.id, ordinal=i, text=t, embedding=embed(t)))
    session.flush()
    return b


def _cited_source_ids(retrieval) -> set[str]:
    return {s.source_id for s in retrieval.sources}


def _citation_refs(retrieval) -> list[str]:
    return [c.ref for c in retrieval.citations]


def test_single_partition_over_all_brains_is_identical_to_baseline(db_session):
    """OSS default (partitions=None → ONE local partition over all brain_ids): the fused
    result must be ORDER-IDENTICAL to today's single-session retrieve() — same grouping, same KNN,
    same gate/walk, and fuse_contributions' single-list fast path leaves the order untouched."""
    a = _seed_brain(db_session, name="Atlas", prefix="atlas")
    b = _seed_brain(db_session, name="Helios", prefix="helios")
    settings = Settings(_env_file=None)
    llm = FakeLLM(responses=["answer"])

    baseline = retrieve(session=db_session, settings=settings, llm=llm,
                        brain_ids=[a.id, b.id], question=QUESTION)

    contribution = LocalPartition(db_session, [a.id, b.id], llm, settings).retrieve(QUESTION)
    partitioned = fuse_contributions([contribution], settings=settings, llm=llm, question=QUESTION)

    # Byte-identical citations (same refs, SAME order) — the strongest equivalence, and exactly the
    # default the real pipeline will extract to.
    assert _citation_refs(partitioned) == _citation_refs(baseline)
    assert _cited_source_ids(partitioned) == _cited_source_ids(baseline)
    assert partitioned.context.text == baseline.context.text
    assert partitioned.prompt == baseline.prompt


def test_two_partitions_rrf_fused_equivalent_to_baseline(db_session):
    """The multi-partition boundary (the cross-tenant / federated reality): split
    retrieval into ONE partition per brain, each self-enriched, RRF-fuse the contributions — the
    surviving cited SOURCE SET must equal baseline's, with BOTH brains represented."""
    a = _seed_brain(db_session, name="Atlas", prefix="atlas")
    b = _seed_brain(db_session, name="Helios", prefix="helios")
    settings = Settings(_env_file=None)
    llm = FakeLLM(responses=["answer"])

    baseline = retrieve(session=db_session, settings=settings, llm=llm,
                        brain_ids=[a.id, b.id], question=QUESTION)

    part_a = LocalPartition(db_session, [a.id], llm, settings).retrieve(QUESTION)
    part_b = LocalPartition(db_session, [b.id], llm, settings).retrieve(QUESTION)
    partitioned = fuse_contributions([part_a, part_b], settings=settings, llm=llm, question=QUESTION)

    # CORE equivalence: the same SET of surviving cited sources (rank ties tolerated → set, not order).
    assert _cited_source_ids(partitioned) == _cited_source_ids(baseline)
    # And the same set of surviving cited chunk refs (proves nothing was dropped/duplicated by fusion).
    assert set(_citation_refs(partitioned)) == set(_citation_refs(baseline))

    # BOTH brains represented in the fused answer (multi-tenant contribution actually merged).
    cited_brain_ids = {c.brain_id for c in partitioned.citations}
    assert cited_brain_ids == {str(a.id), str(b.id)}


def test_two_partitions_merge_each_brains_graph_context(db_session):
    """Per-partition ENRICHMENT: each partition walks ITS OWN graph and returns its own context; the
    coordinator merges them. Prove both brains' graph concepts reach the fused trace, and that the
    per-partition contribution is self-contained (carries seeds WITH text + its own graph_nodes)."""
    a = _seed_brain(db_session, name="Atlas", prefix="atlas")
    b = _seed_brain(db_session, name="Helios", prefix="helios")
    settings = Settings(_env_file=None)
    llm = FakeLLM(responses=["answer"])

    part_a = LocalPartition(db_session, [a.id], llm, settings).retrieve(QUESTION)
    part_b = LocalPartition(db_session, [b.id], llm, settings).retrieve(QUESTION)

    # Each contribution is self-contained: ranked seeds carry their passage TEXT + provenance label.
    assert part_a.seeds and all(s.text and s.source_title for s in part_a.seeds)
    assert isinstance(part_a, RetrievalContribution)
    # A partition only ever carries its OWN brain's content (the cross-tenant isolation the boundary
    # exists to give — a remote partition physically cannot return another tenant's rows).
    assert {s.brain_id for s in part_a.seeds} == {str(a.id)}
    assert {s.brain_id for s in part_b.seeds} == {str(b.id)}

    fused = fuse_contributions([part_a, part_b], settings=settings, llm=llm, question=QUESTION)
    concept_names = {tc.name for tc in fused.trace.concepts}
    # Both brains' entities reached the fused graph context (per-partition walks unioned).
    assert any("atlas" in n.lower() for n in concept_names), concept_names
    assert any("helios" in n.lower() for n in concept_names), concept_names


def test_two_partitions_graph_matches_baseline_graph_context(db_session):
    """The cross-partition-edge finding, proven: in OSS every edge is single-brain (brain_id-scoped),
    so the UNION of per-partition graph walks equals baseline's joint walk over the same brains — the
    fused graph-concept set matches baseline's exactly. (Under a cross-tenant deployment this still holds:
    a partition only ever walks its own tenant's graph, and there are no cross-tenant edges.)"""
    a = _seed_brain(db_session, name="Atlas", prefix="atlas")
    b = _seed_brain(db_session, name="Helios", prefix="helios")
    settings = Settings(_env_file=None)
    llm = FakeLLM(responses=["answer"])

    baseline = retrieve(session=db_session, settings=settings, llm=llm,
                        brain_ids=[a.id, b.id], question=QUESTION)
    part_a = LocalPartition(db_session, [a.id], llm, settings).retrieve(QUESTION)
    part_b = LocalPartition(db_session, [b.id], llm, settings).retrieve(QUESTION)
    fused = fuse_contributions([part_a, part_b], settings=settings, llm=llm, question=QUESTION)

    baseline_concepts = {tc.name for tc in baseline.trace.concepts}
    fused_concepts = {tc.name for tc in fused.trace.concepts}
    assert fused_concepts == baseline_concepts


# --- the ONE-WAY-DOOR finding: the truncation regime (pool > seed_k) ------------------------------
# Below seed_k everything survives, so equivalence is trivial. The interesting (and load-bearing)
# regime is when the candidate pool EXCEEDS seed_k, forcing a truncation. Here the prototype found
# the precise, PRINCIPLED boundary between the two paths — verified, not assumed:
#
#   * Today's baseline groups brains by EMBEDDER. Same-embedder brains form ONE group → a SINGLE
#     global KNN → truncated to seed_k by RAW COSINE SCORE (winner-takes-all across brains). Only
#     MIXED-embedder brains make baseline itself RRF-fuse per-group ranked lists.
#   * The partition seam is LOCATION-AGNOSTIC: a remote/cloud partition returns RANKS, not
#     scores comparable to another partition's — so the coordinator can ONLY fuse by rank (rrf_merge).
#
# Consequence (the finding the partition seam must inherit): multi-partition retrieval turns the SAME-embedder
# multi-brain case into rank-fusion — i.e. it makes it behave EXACTLY like today's MIXED-embedder
# case (fair per-partition round-robin) instead of raw-score winner-takes-all. That is the correct
# and ONLY option across a real tenant/location boundary, and it is a behavior baseline ALREADY
# ships for mixed embedders. The invariants that hold and matter:
#   1. The OSS DEFAULT (partitions=None → ONE partition over all brain_ids) stays
#      BYTE-IDENTICAL even under truncation (single-list fast path — nothing re-fuses). ← test A
#   2. Multi-partition never DROPS a source baseline kept, pre-coordinator-narrow (base ⊆ union). ← B
#   3. For MIXED-embedder brains, multi-partition + coordinator narrow == baseline EXACTLY, even
#      under truncation — because baseline is itself rank-fusing there. ← test C


def test_truncation_single_partition_stays_byte_identical(db_session):
    """Invariant 1 (the OSS default the partition seam extracts to): even with a pool FAR larger than seed_k, ONE
    partition over ALL brain_ids fused alone is byte-identical to baseline — the single-list fast
    path never re-fuses, so truncation happens once, exactly as today. This is the case that must
    never regress; the multi-partition divergence below only ever affects the multi-tenant/federated path."""
    a = _seed_brain_bulk(db_session, name="Atlas", prefix="atlas", n=12)
    b = _seed_brain_bulk(db_session, name="Helios", prefix="helios", n=12)
    settings = Settings(_env_file=None, retrieval_seed_k=8, retrieval_gate=False, retrieval_ppr=False)
    llm = FakeLLM(responses=["x"])
    q = "which datastore keeps records durable and consistent"

    baseline = retrieve(session=db_session, settings=settings, llm=llm,
                        brain_ids=[a.id, b.id], question=q)
    one = LocalPartition(db_session, [a.id, b.id], llm, settings).retrieve(q)
    partitioned = fuse_contributions([one], settings=settings, llm=llm, question=q)

    assert _citation_refs(partitioned) == _citation_refs(baseline)   # exact order, in the truncation regime
    assert partitioned.context.text == baseline.context.text
    # Genuinely truncating (pool of 24 chunks, only seed_k=8 survive) — the invariant isn't vacuous.
    assert 0 < len(baseline.citations) <= settings.retrieval_seed_k


def test_truncation_multi_partition_never_drops_a_baseline_source(db_session):
    """Invariant 2: split one-per-brain (same embedder), pool > seed_k. Baseline truncates the joint
    pool by raw score; each partition truncates its OWN pool. The UNION of partition seeds is a
    SUPERSET of baseline's kept chunks — the boundary never DROPS something baseline retrieved (it
    can only surface MORE, which a coordinator narrow then trims). Proves nothing is lost at the seam."""
    a = _seed_brain_bulk(db_session, name="Atlas", prefix="atlas", n=10)
    b = _seed_brain_bulk(db_session, name="Helios", prefix="helios", n=10)
    settings = Settings(_env_file=None, retrieval_seed_k=8, retrieval_gate=False,
                        retrieval_ppr=False, retrieval_hybrid=False)  # vector-only: deterministic KNN
    llm = FakeLLM(responses=["x"])
    q = "which datastore keeps records durable and consistent"

    baseline = retrieve(session=db_session, settings=settings, llm=llm,
                        brain_ids=[a.id, b.id], question=q)
    part_a = LocalPartition(db_session, [a.id], llm, settings).retrieve(q)
    part_b = LocalPartition(db_session, [b.id], llm, settings).retrieve(q)

    base_refs = set(_citation_refs(baseline))
    union_refs = {f"{h.kind}:{h.ref_id}" for h in (part_a.seeds + part_b.seeds)}
    assert base_refs <= union_refs                # nothing baseline kept is lost across the boundary
    assert len(base_refs) == settings.retrieval_seed_k   # baseline is genuinely truncating


def test_mixed_embedder_multi_partition_narrow_equals_baseline(db_session):
    """Invariant 3 — the seam IS baseline's own mixed-embedder behavior: when the brains use
    DIFFERENT embedders, baseline itself RRF-fuses per group. So multi-partition + a coordinator
    seed_k narrow (rrf_merge to seed_k) reproduces baseline's surviving set EXACTLY, even under
    truncation. This is the proof that the rank-fusion boundary is the right one: it equals today's
    behavior precisely in the case that already crosses an embedder (≈ a location) boundary."""
    a = create_brain(db_session, name="Atlas", embed_model_id="fake-embedding", embed_dim=None)
    b = create_brain(db_session, name="Helios", embed_model_id="other/model", embed_dim=None)
    db_session.flush()
    embed = FakeLLM(responses=[]).embed
    for brain, prefix, n in [(a, "atlas", 10), (b, "helios", 10)]:
        src = Source(brain_id=brain.id, title=f"{prefix}-doc", storage_uri=f"mem://{prefix}")
        db_session.add(src); db_session.flush()
        for i in range(n):
            t = f"{prefix} fact {i}: the datastore keeps records durable and consistent across {i} zones"
            db_session.add(Chunk(brain_id=brain.id, source_id=src.id, ordinal=i, text=t,
                                 embedding=embed(t)))
    db_session.flush()
    settings = Settings(_env_file=None, retrieval_seed_k=8, retrieval_gate=False,
                        retrieval_ppr=False, retrieval_hybrid=False)
    llm = FakeLLM(responses=["x"])
    q = "which datastore keeps records durable and consistent"

    baseline = retrieve(session=db_session, settings=settings, llm=llm,
                        brain_ids=[a.id, b.id], question=q)
    part_a = LocalPartition(db_session, [a.id], llm, settings).retrieve(q)
    part_b = LocalPartition(db_session, [b.id], llm, settings).retrieve(q)

    narrowed = rrf_merge([part_a.seeds, part_b.seeds], k=settings.retrieval_seed_k)
    narrowed_refs = {f"{h.kind}:{h.ref_id}" for h in narrowed}
    assert narrowed_refs == set(_citation_refs(baseline))
