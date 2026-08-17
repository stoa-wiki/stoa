"""Richer "how stoa found this" provenance.

The caller-facing trace now carries the QUANTITATIVE story of how the answer was derived:
  * a per-passage relevance `score` on each seed chunk,
  * a candidate -> selected FUNNEL count per retrieval stage (how many went in, how many
    survived), and
  * the `models` actually used (embed / rerank / chat).

Every new field is OPTIONAL (None / unset when a path doesn't populate it), so the single-user
golden path and the eval path are unchanged when they're absent.
"""
from __future__ import annotations

from stoa.config import Settings
from stoa.models import Chunk, Source
from stoa.providers.llm import FakeLLM
from stoa.providers.reranker import FakeReranker
from stoa.repository import create_brain
from stoa.retrieval import pipeline
from stoa.retrieval.pipeline import _build_trace, _trace_view, retrieve
from stoa.retrieval.schemas import RetrievalStage, RetrievalTrace, RetrievalTraceView, SeedChunk


def _seed_brain_with_chunks(db_session, n, reranker="local/x"):
    """A brain with n embedded chunks (n > seed_k so there is a real funnel), stamped with a
    reranker model id so a (monkeypatched) FakeReranker resolves."""
    b = create_brain(db_session, name="W", embed_model_id="fake-embedding",
                     reranker_model_id=reranker)
    db_session.flush()
    src = Source(brain_id=b.id, title="doc.md", storage_uri="file://x", status="ingested")
    db_session.add(src); db_session.flush()
    llm = FakeLLM(responses=["answer"])
    for i in range(n):
        db_session.add(Chunk(brain_id=b.id, source_id=src.id, text=f"chunk text number {i}",
                             ordinal=i, embedding=llm.embed(f"chunk text number {i}")))
    db_session.flush()
    return b, llm


def _view(db_session, monkeypatch, *, reranker="local/x"):
    b, llm = _seed_brain_with_chunks(db_session, 20, reranker=reranker)
    monkeypatch.setattr(pipeline, "build_reranker_for", lambda mid, s, sess: FakeReranker() if mid else None)
    s = Settings(retrieval_seed_k=8, retrieval_candidate_k=50)
    r = retrieve(session=db_session, settings=s, llm=llm, brain_ids=[b.id], question="chunk")
    return _trace_view(r)


# --- new data: per-passage score --------------------------------------------------------------------

def test_trace_view_carries_per_passage_score(db_session, monkeypatch):
    view = _view(db_session, monkeypatch)
    assert view is not None and view.seed_chunks
    # each retrieved seed chunk now carries the relevance score the pipeline assigned it (a float).
    assert all(c.score is not None for c in view.seed_chunks)
    assert all(isinstance(c.score, float) for c in view.seed_chunks)


# --- new data: candidate -> selected funnel per stage -----------------------------------------------

def test_trace_view_carries_stage_funnel_counts(db_session, monkeypatch):
    view = _view(db_session, monkeypatch)
    fuse = next(st for st in view.stages if st.name == "fuse")
    # fuse merged N hits from the arms down to M unique candidates.
    assert fuse.candidates is not None and fuse.selected is not None
    assert fuse.candidates >= fuse.selected >= 1
    rerank = next(st for st in view.stages if st.name == "rerank")
    # the headline funnel: the fused candidate pool -> the final kept seeds (whether rerank ran or
    # was gate-skipped, the counts are recorded).
    assert rerank.candidates is not None and rerank.selected is not None
    assert rerank.candidates >= rerank.selected


# --- new data: models used --------------------------------------------------------------------------

def test_trace_view_carries_models_mapping(db_session, monkeypatch):
    view = _view(db_session, monkeypatch)
    assert view.models is not None
    assert view.models.get("embed")   # the embedder that searched by meaning
    assert view.models.get("chat")    # the model that wrote the answer
    assert view.models.get("rerank")  # a reranker resolved on this path


def test_models_omit_rerank_when_no_reranker(db_session, monkeypatch):
    # a brain with NO reranker configured: the models map still names embed + chat, and simply
    # omits "rerank" (nothing to name) — no empty/placeholder key.
    view = _view(db_session, monkeypatch, reranker="")
    assert view.models is not None
    assert view.models.get("embed") and view.models.get("chat")
    assert "rerank" not in view.models


# --- optionality: absent by default (golden path / eval path unchanged) -----------------------------

def test_new_fields_optional_and_default_absent():
    # Bare schema construction: the new fields default to None so an unpopulated path is unchanged.
    assert SeedChunk(source_title="s", text="t").score is None
    st = RetrievalStage(name="vector", ran=True)
    assert st.candidates is None and st.selected is None
    assert RetrievalTrace().models is None
    assert RetrievalTraceView().models is None


def test_eval_build_trace_leaves_models_none(db_session):
    # The eval/debug _build_trace path (no llm/models context) must not fabricate a models map.
    from stoa.retrieval.schemas import SeedHit

    class _FakeChunkSession:
        def execute(self, _stmt):
            return []

    trace = _build_trace(_FakeChunkSession(), [SeedHit(kind="node", ref_id="x", brain_id="b",
                                                        text="t", score=0.0)], [], depth=1)
    assert trace.models is None
