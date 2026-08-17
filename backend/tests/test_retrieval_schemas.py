from stoa.retrieval.schemas import (
    SeedHit, GraphContextNode, Citation, ContextBlock, ChatAnswer,
    RetrievalStage, RetrievalTrace,
)


def test_seedhit_and_citation():
    s = SeedHit(kind="chunk", ref_id="11111111-1111-1111-1111-111111111111",
                brain_id="22222222-2222-2222-2222-222222222222",
                text="Alice joined Acme in 2020", score=0.12, source_title="notes.txt")
    assert s.kind == "chunk" and s.score == 0.12


def test_contextblock_and_answer():
    cb = ContextBlock(text="[1] Alice joined Acme in 2020 (notes.txt)",
                      citations=[Citation(n=1, source_title="notes.txt",
                                          brain_name="Work", ref="chunk:abc")])
    ans = ChatAnswer(text="Alice joined in 2020 [1].", citations=cb.citations)
    assert ans.citations[0].n == 1
    assert "[1]" in ans.text


def test_retrieval_note_defaults_empty():
    from stoa.retrieval.schemas import Retrieval, ContextBlock
    r = Retrieval(prompt="p", context=ContextBlock(text="c"))
    assert r.retrieval_note == ""


def test_retrieval_stage_defaults():
    s = RetrievalStage(name="rerank", ran=True, detail="local:ms-marco-MiniLM-L-12-v2")
    assert s.name == "rerank" and s.ran is True
    assert s.detail == "local:ms-marco-MiniLM-L-12-v2"


def test_retrieval_stage_detail_optional():
    s = RetrievalStage(name="fuse", ran=True)
    assert s.detail == ""


def test_trace_carries_ordered_stages():
    t = RetrievalTrace(stages=[RetrievalStage(name="vector", ran=True),
                               RetrievalStage(name="rerank", ran=False, detail="off")])
    assert [s.name for s in t.stages] == ["vector", "rerank"]
    assert t.stages[1].ran is False


def test_trace_stages_default_empty():
    assert RetrievalTrace().stages == []


def test_chat_answer_has_retrieval_note():
    a = ChatAnswer(text="hi", retrieval_note="hybrid + reranked (local)")
    assert a.retrieval_note == "hybrid + reranked (local)"
    assert ChatAnswer(text="hi").retrieval_note == ""


def test_citation_has_brain_id_and_brain_name_defaults():
    from stoa.retrieval.schemas import Citation
    c = Citation(n=1, source_title="notes.txt", ref="chunk:x")
    assert c.brain_id == ""
    assert c.brain_name == ""
    c2 = Citation(n=2, source_title="t", ref="chunk:y", brain_id="bid", brain_name="Work")
    assert c2.brain_id == "bid"
    assert c2.brain_name == "Work"
