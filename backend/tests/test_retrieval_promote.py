from stoa.retrieval.promote import promote_bridge_chunks
from stoa.retrieval.schemas import SeedHit


def _hit(title, text, ref="r"):
    return SeedHit(kind="chunk", ref_id=ref, brain_id="b", text=text, score=0.0, source_title=title)


def test_promotes_highest_pool_chunk_for_an_eligible_bridge_source():
    pool = [_hit("seed-doc", "already a seed"),
            _hit("bridge-doc", "the bridge fact", ref="c2"),
            _hit("other", "irrelevant")]
    existing = [_hit("seed-doc", "already a seed")]
    out = promote_bridge_chunks(pool, existing, eligible_titles=["bridge-doc"], k=3)
    assert len(out) == 1
    assert out[0].source_title == "bridge-doc"
    assert out[0].ref_id == "c2"


def test_never_double_promotes_an_existing_seed():
    pool = [_hit("bridge-doc", "the bridge fact")]
    existing = [_hit("bridge-doc", "the bridge fact")]   # same (title, text) already a seed
    assert promote_bridge_chunks(pool, existing, ["bridge-doc"], k=3) == []


def test_respects_k_bound():
    pool = [_hit("d1", "a", "c1"), _hit("d2", "b", "c2"), _hit("d3", "c", "c3")]
    out = promote_bridge_chunks(pool, [], ["d1", "d2", "d3"], k=2)
    assert len(out) == 2


def test_no_eligible_titles_or_zero_k_promotes_nothing():
    pool = [_hit("d1", "a")]
    assert promote_bridge_chunks(pool, [], [], k=3) == []
    assert promote_bridge_chunks(pool, [], ["d1"], k=0) == []


def test_promotes_highest_ranked_eligible_chunk_when_more_than_k_compete():
    # Two eligible chunks from the SAME bridge source compete for k=1. The pool is best-first
    # (RRF-ordered), so the HIGHER-ranked one (earlier in the pool) must win — this guards the
    # "promote the BEST bridge chunk" claim against any internal reorder/reverse of the pool.
    pool = [_hit("bridge-doc", "high-ranked bridge fact", ref="high"),
            _hit("bridge-doc", "low-ranked bridge fact", ref="low")]
    out = promote_bridge_chunks(pool, [], ["bridge-doc"], k=1)
    assert len(out) == 1
    assert out[0].ref_id == "high"   # the earlier (higher-ranked) pool entry, not "low"
