"""RED-TEAM CHECK 3 (D13): a stoa_url / trace id / source entry can NEVER point at a brain or source
the caller can't see. Two layers enforce this:
  1. authorize_brain / resolve_brain reject an ask against an unauthorized brain outright (covered in
     test_mcp_authz_matrix.test_cannot_ask_a_brain_you_cannot_see).
  2. retrieval is SCOPED to the authorized brain_ids, so sources[] + the trace can only contain ids
     from those brains — proven here with a two-brain corpus.
"""
from __future__ import annotations

from stoa.config import Settings
from stoa.models import Brain, Chunk, Source
from stoa.providers.llm import FakeLLM
from stoa.retrieval.pipeline import answer, retrieve


def _brain_with_chunk(session, name, text, *, dim=8):
    b = Brain(name=name, embed_model_id="fake/embed", embed_dim=dim)
    session.add(b); session.flush()
    src = Source(brain_id=b.id, title=f"{name}-doc", storage_uri=f"mem://{name}", status="ingested")
    session.add(src); session.flush()
    ch = Chunk(brain_id=b.id, source_id=src.id, text=text, ordinal=0, embedding=[0.1] * dim)
    session.add(ch); session.flush()
    return b, src, ch


def test_sources_and_trace_never_leak_other_brains_ids(db_session):
    a_brain, a_src, a_ch = _brain_with_chunk(db_session, "alpha", "Alpha revenue grew 40 percent.")
    b_brain, b_src, b_ch = _brain_with_chunk(db_session, "beta", "Beta secret revenue figures.")
    settings = Settings(llm_provider="fake")
    llm = FakeLLM(responses=["ans [1]."], embed_dim=8)

    # Retrieve scoped to ONLY brain A.
    r = retrieve(session=db_session, settings=settings, llm=llm, brain_ids=[a_brain.id],
                 question="revenue", public_origin="https://stoa.example.com")

    a_ids = {str(a_src.id)}
    forbidden = {str(b_src.id)}

    # sources[] contains only A's source id + A's brain id; never B's.
    for s in r.sources:
        assert s.source_id not in forbidden, "leaked another brain's source id into sources[]"
        assert s.brain_id == str(a_brain.id), "sources[] carried a foreign brain_id"
        # the deep-link path embeds only A's brain + source ids.
        assert str(b_src.id) not in s.stoa_url and str(b_brain.id) not in s.stoa_url

    # trace ids are scoped to A too.
    assert r.trace is not None
    all_trace_ids = set(r.trace.seed_source_ids) | set(r.trace.context_source_ids)
    assert all_trace_ids <= a_ids, f"trace leaked ids outside brain A: {all_trace_ids - a_ids}"
    assert not (all_trace_ids & forbidden)


def test_trace_view_on_answer_scoped(db_session):
    a_brain, a_src, a_ch = _brain_with_chunk(db_session, "alpha", "Alpha revenue.")
    b_brain, b_src, b_ch = _brain_with_chunk(db_session, "beta", "Beta secret.")
    a = answer(session=db_session, settings=Settings(llm_provider="fake"),
               llm=FakeLLM(responses=["x [1]."], embed_dim=8), brain_ids=[a_brain.id],
               question="revenue", include_trace=True, public_origin="https://stoa.example.com")
    ids = set(a.trace.seed_source_ids) | set(a.trace.context_source_ids)
    assert str(b_src.id) not in ids
    for s in a.sources:
        assert s.brain_id == str(a_brain.id)


def test_trace_view_content_never_leaks_other_brains_chunks(db_session):
    """round-4 visibility boundary: the enriched trace exposes the ACTUAL retrieved chunk text +
    traversed concepts, but scoped to brain A ONLY — brain B's chunk text / brain_id must NEVER
    appear, even though the trace now carries real content. This is the exact regression the
    round-4 content-exposure could introduce, so it gets its own assertion."""
    a_brain, a_src, a_ch = _brain_with_chunk(db_session, "alpha", "Alpha revenue grew 40 percent.")
    b_brain, b_src, b_ch = _brain_with_chunk(db_session, "beta", "Beta SECRET revenue figures leak.")
    a = answer(session=db_session, settings=Settings(llm_provider="fake"),
               llm=FakeLLM(responses=["x [1]."], embed_dim=8), brain_ids=[a_brain.id],
               question="revenue", include_trace=True, public_origin="https://stoa.example.com")
    # The trace carries real content now (A's chunk), NOT just stage labels.
    assert a.trace is not None
    all_chunk_text = " ".join(c.text for c in a.trace.seed_chunks)
    assert "Alpha revenue" in all_chunk_text, "trace should expose A's real chunk text"
    # …but NEVER brain B's chunk text or brain id, anywhere in the exposed content.
    for c in a.trace.seed_chunks:
        assert "SECRET" not in c.text, "leaked another brain's chunk text into the trace"
        assert c.brain_id in ("", str(a_brain.id)), "trace chunk carried a foreign brain_id"
    for concept in a.trace.concepts:
        assert concept.brain_id in ("", str(a_brain.id)), "trace concept carried a foreign brain_id"
