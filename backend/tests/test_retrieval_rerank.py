from stoa.config import Settings
from stoa.providers.reranker import FakeReranker, RerankerUnavailable
from stoa.retrieval.pipeline import _rerank_worthwhile, _safe_rerank
from stoa.retrieval.schemas import SeedHit


def _hits(n):
    return [SeedHit(kind="chunk", ref_id=str(i), brain_id="b", text=f"t{i}", score=0.0)
            for i in range(n)]


def test_rerank_worthwhile_needs_a_funnel():
    s = Settings(retrieval_seed_k=8)
    assert _rerank_worthwhile(_hits(20), s) is True      # pool > seed_k: a real funnel
    assert _rerank_worthwhile(_hits(8), s) is False      # pool == seed_k: nothing to narrow
    assert _rerank_worthwhile(_hits(1), s) is False      # single candidate: nothing to reorder
    assert _rerank_worthwhile([], s) is False


def test_safe_rerank_success_returns_reranked_and_no_note():
    out, note = _safe_rerank(FakeReranker(), "q", _hits(4), top_n=2)
    assert [h.ref_id for h in out] == ["3", "2"]         # FakeReranker reversed + truncated
    assert note == ""


def test_safe_rerank_failure_falls_open_to_rrf_order():
    class Boom(FakeReranker):
        def rerank(self, query, hits, top_n):
            raise RerankerUnavailable("install flashrank")
    out, note = _safe_rerank(Boom(), "q", _hits(4), top_n=2)
    assert [h.ref_id for h in out] == ["0", "1"]         # original RRF order, narrowed to top_n
    assert "rerank" in note.lower()
    assert "install flashrank" in note                    # actionable message preserved


def test_safe_rerank_lets_spend_exceeded_propagate_not_a_note(monkeypatch):
    """A cap rejection is NOT a reranker failure. _safe_rerank's fail-open broad-except must
    NOT swallow SpendExceeded into a degraded note — it must PROPAGATE so it maps to the clean 402
    (mirrors the LLM seam, which keeps SpendExceeded out of its provider-error mapping). This drives
    the REAL prod path: HostedReranker.rerank runs the pre-call spend-gate and is only ever reached
    through _safe_rerank, so if _safe_rerank ate it the 402 would never surface — it'd silently
    degrade to RRF."""
    from stoa.api.spend import SpendExceeded, set_spend_gate
    from stoa.providers import reranker as rr

    called = {"litellm": False}
    # If the gate DIDN'T reject before dispatch, litellm.rerank would run and succeed — so an
    # exception surfacing here can ONLY be the gate's SpendExceeded, not a downstream failure.
    monkeypatch.setattr(rr.litellm, "rerank",
                        lambda **kw: called.update(litellm=True) or {"results": []})

    def gate(ctx):
        if ctx.task == "rerank":
            raise SpendExceeded("rerank cap reached")

    set_spend_gate(gate)
    try:
        hosted = rr.HostedReranker("cohere/rerank-english-v3.0", Settings())
        with pytest.raises(SpendExceeded):
            _safe_rerank(hosted, "q", _hits(4), top_n=2)   # NOT a returned (hits, note) tuple
    finally:
        set_spend_gate(None)
    assert called["litellm"] is False                      # gate rejected before the hosted call


def test_safe_rerank_still_fails_open_on_genuine_reranker_failure():
    """Regression guard for the fail-open fix: a REAL reranker failure (RerankerUnavailable, or any other
    non-SpendExceeded exception) must STILL fail open to fused[:top_n] + a note — the propagate-
    SpendExceeded change must not turn genuine failures into hard errors."""
    class BoomUnavailable(FakeReranker):
        def rerank(self, query, hits, top_n):
            raise RerankerUnavailable("model weights unreachable")

    class BoomGeneric(FakeReranker):
        def rerank(self, query, hits, top_n):
            raise RuntimeError("some other reranker bug")

    out, note = _safe_rerank(BoomUnavailable(), "q", _hits(4), top_n=2)
    assert [h.ref_id for h in out] == ["0", "1"]           # RRF order preserved, fail-open
    assert "unavailable" in note.lower()

    out2, note2 = _safe_rerank(BoomGeneric(), "q", _hits(4), top_n=2)
    assert [h.ref_id for h in out2] == ["0", "1"]          # generic bug also fails open
    assert "RuntimeError" in note2


import pytest
from stoa.providers.llm import FakeLLM
from stoa.repository import create_brain
from stoa.models import Source, Chunk
from stoa.retrieval import pipeline


def _seed_brain_with_chunks(db_session, n: int, reranker: str = ""):
    """A brain with n chunks (enough to exceed seed_k so there's a funnel). `reranker` stamps the
    per-brain reranker model id."""
    b = create_brain(db_session, name="W", embed_model_id="fake-embedding",
                     reranker_model_id=reranker)
    db_session.flush()
    src = Source(brain_id=b.id, title="doc.md", storage_uri="file://x")
    db_session.add(src); db_session.flush()
    llm = FakeLLM(responses=["answer"])
    for i in range(n):
        db_session.add(Chunk(brain_id=b.id, source_id=src.id, text=f"chunk text number {i}",
                             ordinal=i, embedding=llm.embed(f"chunk text number {i}")))
    db_session.flush()
    return b, llm


@pytest.mark.usefixtures("db_session")
def test_retrieve_no_reranker_is_unchanged_path(db_session):
    """A brain with no reranker configured: trace records rerank ran=False, detail='off'."""
    b, llm = _seed_brain_with_chunks(db_session, 20, reranker="")
    s = Settings(retrieval_hybrid=True, retrieval_seed_k=8, retrieval_candidate_k=50)
    r = pipeline.retrieve(session=db_session, settings=s, llm=llm, brain_ids=[b.id], question="chunk")
    rerank_stage = next(st for st in r.trace.stages if st.name == "rerank")
    assert rerank_stage.ran is False
    assert rerank_stage.detail == "off"
    assert len(r.trace.seed_source_ids) >= 1


@pytest.mark.usefixtures("db_session")
def test_retrieve_with_fake_reranker_runs_and_records_stage(db_session, monkeypatch):
    """A brain whose reranker resolves to FakeReranker: rerank stage ran=True; retrieval_note shows it."""
    b, llm = _seed_brain_with_chunks(db_session, 20, reranker="local/x")
    monkeypatch.setattr(pipeline, "build_reranker_for", lambda mid, s, sess: FakeReranker() if mid else None)
    s = Settings(retrieval_seed_k=8, retrieval_candidate_k=50)
    r = pipeline.retrieve(session=db_session, settings=s, llm=llm, brain_ids=[b.id], question="chunk")
    rerank_stage = next(st for st in r.trace.stages if st.name == "rerank")
    assert rerank_stage.ran is True
    assert rerank_stage.detail == "fake"
    assert "rerank" in r.retrieval_note.lower()


@pytest.mark.usefixtures("db_session")
def test_retrieve_reranker_failure_fails_open(db_session, monkeypatch):
    """If the reranker raises, retrieve() still produces seeds (RRF order) + a note; never raises."""
    b, llm = _seed_brain_with_chunks(db_session, 20, reranker="local/x")

    class Boom(FakeReranker):
        def rerank(self, query, hits, top_n):
            raise RerankerUnavailable("install flashrank")
    monkeypatch.setattr(pipeline, "build_reranker_for", lambda mid, s, sess: Boom() if mid else None)
    s = Settings(retrieval_seed_k=8, retrieval_candidate_k=50)
    r = pipeline.retrieve(session=db_session, settings=s, llm=llm, brain_ids=[b.id], question="chunk")
    assert len(r.trace.seed_source_ids) >= 1               # produced seeds, did not raise
    assert "rerank" in r.retrieval_note.lower()
    rerank_stage = next(st for st in r.trace.stages if st.name == "rerank")
    assert rerank_stage.ran is False                        # it tried but fell open
    assert "unavailable" in rerank_stage.detail.lower()


@pytest.mark.usefixtures("db_session")
def test_retrieve_stage_attribution_on_lexical_failure(db_session, monkeypatch):
    """When the lexical arm fails, the LEXICAL stage shows ran=False with its own reason — not the
    vector stage; the vector stage stays attributed to the vector arm only (transparency fidelity)."""
    b, llm = _seed_brain_with_chunks(db_session, 20, reranker="")

    def _boom(*a, **k):
        raise RuntimeError("FTS exploded")
    monkeypatch.setattr(pipeline, "lexical_search", _boom)

    s = Settings(retrieval_hybrid=True, retrieval_seed_k=8, retrieval_candidate_k=50)
    r = pipeline.retrieve(session=db_session, settings=s, llm=llm, brain_ids=[b.id], question="chunk")
    lex_stage = next(st for st in r.trace.stages if st.name == "lexical")
    vec_stage = next(st for st in r.trace.stages if st.name == "vector")
    assert lex_stage.ran is False                       # lexical actually failed
    assert "lexical" in lex_stage.detail.lower() or "semantic-only" in lex_stage.detail.lower()
    assert "lexical" not in vec_stage.detail.lower()    # the lexical failure is NOT mis-attributed to vector
    # vector still ran (its hits are present) and the answer still came back (fail-open)
    assert vec_stage.ran is True
    assert len(r.trace.seed_source_ids) >= 1


@pytest.mark.usefixtures("db_session")
def test_answer_propagates_retrieval_note(db_session, monkeypatch):
    from stoa.retrieval.pipeline import answer as run_answer
    b, llm = _seed_brain_with_chunks(db_session, 20, reranker="local/x")
    monkeypatch.setattr(pipeline, "build_reranker_for", lambda mid, s, sess: FakeReranker() if mid else None)
    s = Settings(retrieval_seed_k=8, retrieval_candidate_k=50)
    chat = run_answer(session=db_session, settings=s, llm=llm, brain_ids=[b.id], question="chunk")
    assert "rerank" in chat.retrieval_note.lower()


@pytest.mark.usefixtures("db_session")
def test_reranker_override_none_reads_brain_stamp(db_session, monkeypatch):
    """override=None (default) preserves today's behavior: a brain stamped local/x reranks."""
    b, llm = _seed_brain_with_chunks(db_session, 20, reranker="local/x")
    monkeypatch.setattr(pipeline, "build_reranker_for", lambda mid, s, sess: FakeReranker() if mid else None)
    s = Settings(retrieval_seed_k=8, retrieval_candidate_k=50)
    r = pipeline.retrieve(session=db_session, settings=s, llm=llm, brain_ids=[b.id],
                          question="chunk", reranker_override=None)
    rerank_stage = next(st for st in r.trace.stages if st.name == "rerank")
    assert rerank_stage.ran is True


@pytest.mark.usefixtures("db_session")
def test_reranker_override_off_forces_off_despite_brain_stamp(db_session, monkeypatch):
    """override='off' wins over a brain stamped local/x: rerank stage off."""
    b, llm = _seed_brain_with_chunks(db_session, 20, reranker="local/x")
    monkeypatch.setattr(pipeline, "build_reranker_for", lambda mid, s, sess: FakeReranker() if mid else None)
    s = Settings(retrieval_seed_k=8, retrieval_candidate_k=50)
    r = pipeline.retrieve(session=db_session, settings=s, llm=llm, brain_ids=[b.id],
                          question="chunk", reranker_override="off")
    rerank_stage = next(st for st in r.trace.stages if st.name == "rerank")
    assert rerank_stage.ran is False
    assert rerank_stage.detail == "off"


@pytest.mark.usefixtures("db_session")
def test_reranker_override_model_overrides_empty_brain_stamp(db_session, monkeypatch):
    """override='local/x' wins over a brain with NO reranker stamped: rerank runs."""
    b, llm = _seed_brain_with_chunks(db_session, 20, reranker="")
    monkeypatch.setattr(pipeline, "build_reranker_for", lambda mid, s, sess: FakeReranker() if mid else None)
    s = Settings(retrieval_seed_k=8, retrieval_candidate_k=50)
    r = pipeline.retrieve(session=db_session, settings=s, llm=llm, brain_ids=[b.id],
                          question="chunk", reranker_override="local/x")
    rerank_stage = next(st for st in r.trace.stages if st.name == "rerank")
    assert rerank_stage.ran is True
