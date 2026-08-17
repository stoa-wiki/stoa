from stoa.retrieval.groups import rrf_merge
from stoa.retrieval.schemas import SeedHit


def _hit(ref, score=0.0):
    return SeedHit(kind="chunk", ref_id=ref, brain_id="b", text=ref, score=score)


def test_rrf_fuses_vector_and_lexical_lists():
    """A chunk ranked highly by BOTH arms should win; fusion is by rank, not raw score."""
    vector = [_hit("A"), _hit("B"), _hit("C")]     # cosine-distance order (lower=better)
    lexical = [_hit("C"), _hit("D"), _hit("A")]    # ts_rank order (higher=better)
    fused = rrf_merge([vector, lexical], k=4)
    ids = [h.ref_id for h in fused]
    # A (ranks 0 & 2) and C (ranks 2 & 0) appear in both -> fused above the singletons B, D.
    assert set(ids[:2]) == {"A", "C"}
    assert len(fused) == 4  # deduped union capped at k


def test_rrf_dedupes_chunk_found_by_both_arms():
    vector = [_hit("X")]
    lexical = [_hit("X")]
    fused = rrf_merge([vector, lexical], k=8)
    assert [h.ref_id for h in fused] == ["X"]  # one entry, not two


def test_rrf_empty_lexical_equals_vector_only():
    """Fail-open shape: an empty lexical list must reduce to the vector ordering."""
    vector = [_hit("A"), _hit("B"), _hit("C")]
    assert [h.ref_id for h in rrf_merge([vector, []], k=8)] == ["A", "B", "C"]


def test_rrf_single_list_is_passthrough_truncated():
    """Hybrid-OFF + single embedder -> single list -> today's pure-vector behavior, byte-identical."""
    vector = [_hit("A"), _hit("B"), _hit("C")]
    assert [h.ref_id for h in rrf_merge([vector], k=2)] == ["A", "B"]


from stoa.config import Settings
from stoa.models import Source, Chunk
from stoa.repository import create_brain
from stoa.providers.llm import FakeLLM


def _seed_brain(db_session):
    b = create_brain(db_session, name="W"); db_session.flush()
    src = Source(brain_id=b.id, title="spec.md", storage_uri="file://x")
    db_session.add(src); db_session.flush()
    llm = FakeLLM(responses=["answer"])
    facts = [
        "Orion uses error code ORI-429 for rate limiting and ORI-403 for lockout",
        "The recommendation engine reads from the datastore",
        "Quarterly planning happens in week one",
    ]
    for i, f in enumerate(facts):
        db_session.add(Chunk(brain_id=b.id, source_id=src.id, text=f, ordinal=i, embedding=llm.embed(f)))
    db_session.flush()
    return b, llm


def test_retrieve_hybrid_finds_exact_identifier(db_session, monkeypatch):
    """Prove the LEXICAL arm specifically contributes: disable the vector arm entirely, so the
    only way an exact-identifier query can seed a source is via FTS. (Under FakeLLM the vector
    arm would otherwise return every chunk regardless of relevance, masking the lexical arm.)"""
    from stoa.retrieval import pipeline
    b, llm = _seed_brain(db_session)
    # Vector arm contributes nothing → any seed must come from the lexical (FTS) arm.
    monkeypatch.setattr(pipeline, "vector_search", lambda *a, **k: [])

    s = Settings(retrieval_hybrid=True)
    r = pipeline.retrieve(session=db_session, settings=s, llm=llm, brain_ids=[b.id], question="ORI-429")
    assert r.trace is not None
    # The spec.md source (which contains the ORI-429 chunk) must be seeded by FTS alone.
    assert r.trace.seed_source_ids, "lexical arm must seed the exact-term source when vector is empty"
    # And with vector disabled, hybrid-OFF must produce NO seeds for the same query (control).
    s_off = Settings(retrieval_hybrid=False)
    r_off = pipeline.retrieve(session=db_session, settings=s_off, llm=llm, brain_ids=[b.id], question="ORI-429")
    assert r_off.trace is not None
    assert not r_off.trace.seed_source_ids, "with vector disabled and hybrid off, there is no seed source"


def test_retrieve_hybrid_off_is_vector_only(db_session, monkeypatch):
    """retrieval_hybrid=False must not invoke the lexical arm (baseline equivalence)."""
    from stoa.retrieval import pipeline
    b, llm = _seed_brain(db_session)

    called = {"lexical": False}
    real_lexical = pipeline.lexical_search
    def _spy(*a, **k):
        called["lexical"] = True
        return real_lexical(*a, **k)
    monkeypatch.setattr(pipeline, "lexical_search", _spy)

    s = Settings(retrieval_hybrid=False)
    pipeline.retrieve(session=db_session, settings=s, llm=llm, brain_ids=[b.id], question="ORI-429")
    assert called["lexical"] is False


def test_retrieve_fails_open_when_lexical_errors(db_session, monkeypatch):
    """If the lexical arm raises, retrieve() degrades to vector-only + records a note — never 500s."""
    from stoa.retrieval import pipeline
    b, llm = _seed_brain(db_session)

    def _boom(*a, **k):
        raise RuntimeError("FTS exploded")
    monkeypatch.setattr(pipeline, "lexical_search", _boom)

    s = Settings(retrieval_hybrid=True)
    r = pipeline.retrieve(session=db_session, settings=s, llm=llm, brain_ids=[b.id], question="anything")
    assert r.trace is not None              # produced an answer, did not raise
    assert "lexical" in r.retrieval_note.lower() or "semantic-only" in r.retrieval_note.lower()


def test_retrieve_fails_open_when_vector_errors(db_session, monkeypatch):
    """If a vector group raises, retrieve() degrades to the remaining signals (lexical-only) + a note."""
    from stoa.retrieval import pipeline
    b, llm = _seed_brain(db_session)

    def _boom(*a, **k):
        raise RuntimeError("vector exploded")
    monkeypatch.setattr(pipeline, "vector_search", _boom)

    s = Settings(retrieval_hybrid=True)
    r = pipeline.retrieve(session=db_session, settings=s, llm=llm, brain_ids=[b.id], question="ORI-429")
    assert r.trace is not None              # lexical-only still produced a result, did not raise
    assert "semantic" in r.retrieval_note.lower() or "vector" in r.retrieval_note.lower()


def test_retrieve_candidate_k_not_below_seed_k(db_session, monkeypatch):
    """Guard: even if candidate_k is misconfigured below seed_k, each arm is queried with at least
    seed_k candidates so the fused pool is never silently under-populated (no-silent-failures)."""
    from stoa.retrieval import pipeline
    b, llm = _seed_brain(db_session)
    captured = {}
    real_vector = pipeline.vector_search
    def _spy(session, brain_ids, qvec, k):
        captured["k"] = k
        return real_vector(session, brain_ids, qvec, k=k)
    monkeypatch.setattr(pipeline, "vector_search", _spy)

    s = Settings(retrieval_hybrid=True, retrieval_candidate_k=2, retrieval_seed_k=8)
    pipeline.retrieve(session=db_session, settings=s, llm=llm, brain_ids=[b.id], question="ORI-429")
    assert captured["k"] >= 8, "candidate pool must be at least seed_k even if misconfigured lower"
