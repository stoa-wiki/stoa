"""Brains are grouped by their pinned embedder for retrieval. One group = today's single KNN.
Multiple groups = one KNN per group, seeds merged by reciprocal-rank fusion (RRF), plus a concise
mixed-embedder note recommending a re-embed. RRF fuses by RANK because cosine scores from different
embedding models aren't comparable."""
import uuid

from stoa.retrieval.groups import EmbedderGrouping, rrf_merge
from stoa.retrieval.schemas import SeedHit


def test_single_group_is_not_mixed_and_has_no_note():
    g = EmbedderGrouping(groups=[("bedrock/amazon.titan-embed-text-v2:0", [uuid.uuid4(), uuid.uuid4()])])
    assert g.is_mixed is False
    assert g.note == ""


def test_two_groups_are_mixed_with_recommendation():
    b1, b2 = uuid.uuid4(), uuid.uuid4()
    g = EmbedderGrouping(groups=[("bedrock/amazon.titan-embed-text-v2:0", [b1]),
                                 ("openai/text-embedding-3-small", [b2])],
                         names={b1: "Notes", b2: "Work"})
    assert g.is_mixed is True
    note = g.note.lower()
    assert "different" in note and "embedding" in note
    assert "re-embed" in note  # actionable recommendation


def test_rrf_merge_orders_by_fused_rank():
    def seed(ref, score):
        return SeedHit(kind="chunk", ref_id=ref, brain_id="x", text=ref, score=score)
    group_a = [seed("A", 0.10), seed("B", 0.20), seed("C", 0.30)]
    group_b = [seed("B", 0.05), seed("D", 0.15)]            # B is rank 1 here, rank 2 in A
    merged = rrf_merge([group_a, group_b], k=8)
    refs = [s.ref_id for s in merged]
    assert refs[0] == "B"                       # appears near top of both → highest fused rank
    assert set(refs) == {"A", "B", "C", "D"}    # union, deduped
    assert len(refs) == 4


def test_rrf_merge_respects_k():
    def seed(ref):
        return SeedHit(kind="chunk", ref_id=ref, brain_id="x", text=ref, score=0.1)
    big = [[seed(str(i)) for i in range(10)]]
    assert len(rrf_merge(big, k=3)) == 3


def test_rrf_merge_single_list_preserves_order():
    def seed(ref):
        return SeedHit(kind="chunk", ref_id=ref, brain_id="x", text=ref, score=0.1)
    one = [seed("A"), seed("B"), seed("C")]
    assert [s.ref_id for s in rrf_merge([one], k=8)] == ["A", "B", "C"]
