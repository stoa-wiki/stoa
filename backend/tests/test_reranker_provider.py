import sys
import types

import pytest
from stoa.config import Settings
from stoa.providers.reranker import FakeReranker, RerankerProvider, RerankerUnavailable
from stoa.retrieval.schemas import SeedHit


def _hits(n: int) -> list[SeedHit]:
    return [SeedHit(kind="chunk", ref_id=str(i), brain_id="b", text=f"t{i}", score=0.0)
            for i in range(n)]


def test_fake_reranker_is_a_provider():
    assert isinstance(FakeReranker(), RerankerProvider)


def test_fake_reranker_reverses_and_truncates():
    # FakeReranker reverses the list (so a test can SEE reranking happened), then takes top_n.
    out = FakeReranker().rerank("q", _hits(4), top_n=2)
    assert [h.ref_id for h in out] == ["3", "2"]


def test_fake_reranker_does_not_mutate_input():
    hits = _hits(3)
    FakeReranker().rerank("q", hits, top_n=3)
    assert [h.ref_id for h in hits] == ["0", "1", "2"]  # original order intact


def test_fake_reranker_mode_and_model_id():
    fr = FakeReranker()
    assert fr.mode == "fake"
    assert fr.model_id == "fake-reranker"


def test_unavailable_is_an_exception():
    with pytest.raises(RerankerUnavailable):
        raise RerankerUnavailable("boom")


def _install_fake_flashrank(monkeypatch, *, scores_by_text=None):
    """Install a fake `flashrank` module. Ranker(...).rerank(request) returns dicts with `id`
    (the index into passages) and `score`, highest-first — the real FlashRank contract."""
    mod = types.ModuleType("flashrank")

    class RerankRequest:
        def __init__(self, query, passages):
            self.query = query
            self.passages = passages

    class Ranker:
        def __init__(self, model_name=None, **kw):
            self.model_name = model_name

        def rerank(self, request):
            passages = request.passages
            scored = []
            for p in passages:
                s = (scores_by_text or {}).get(p["text"], 1.0 / (p["id"] + 1))
                scored.append({"id": p["id"], "score": s})
            scored.sort(key=lambda d: d["score"], reverse=True)
            return scored

    mod.RerankRequest = RerankRequest
    mod.Ranker = Ranker
    monkeypatch.setitem(sys.modules, "flashrank", mod)
    return mod


def test_local_reranker_orders_by_model_score(monkeypatch):
    from stoa.providers.reranker import LocalReranker
    _install_fake_flashrank(monkeypatch, scores_by_text={"t0": 0.1, "t1": 0.9, "t2": 0.5})
    out = LocalReranker("local/ms-marco-MiniLM-L-12-v2").rerank("q", _hits(3), top_n=2)
    assert [h.ref_id for h in out] == ["1", "2"]   # 0.9, 0.5 win; 0.1 drops
    assert out[0].score == 0.9                     # rerank relevance written onto the surviving hit


def test_local_reranker_model_id_and_mode(monkeypatch):
    from stoa.providers.reranker import LocalReranker
    _install_fake_flashrank(monkeypatch)
    lr = LocalReranker("local/ms-marco-MiniLM-L-12-v2")
    assert lr.mode == "local"
    assert lr.model_id == "local/ms-marco-MiniLM-L-12-v2"


def test_local_reranker_missing_dep_raises_unavailable(monkeypatch):
    from stoa.providers.reranker import LocalReranker, RerankerUnavailable
    # Ensure flashrank import fails even if installed in the dev env.
    monkeypatch.setitem(sys.modules, "flashrank", None)  # import flashrank -> ImportError
    with pytest.raises(RerankerUnavailable):
        LocalReranker("local/ms-marco-MiniLM-L-12-v2").rerank("q", _hits(2), top_n=1)


def test_hosted_reranker_maps_results(monkeypatch):
    from stoa.providers import reranker as rr
    captured = {}

    def fake_rerank(model, query, documents, top_n, **kw):
        captured.update(model=model, query=query, documents=documents, top_n=top_n, params=kw)
        # Cohere-contract response: results carry index + relevance_score, best-first.
        return {"results": [{"index": 2, "relevance_score": 0.9},
                            {"index": 0, "relevance_score": 0.4}]}

    monkeypatch.setattr(rr.litellm, "rerank", fake_rerank)
    s = Settings(aws_region="us-west-2")
    hosted = rr.HostedReranker("bedrock/cohere.rerank-v3-5:0", s)
    out = hosted.rerank("q", _hits(3), top_n=2)
    assert [h.ref_id for h in out] == ["2", "0"]
    assert out[0].score == 0.9
    assert captured["documents"] == ["t0", "t1", "t2"]
    assert captured["top_n"] == 2
    # Bedrock model strings are expanded to the full foundation-model ARN (LiteLLM requirement).
    assert captured["model"] == ("bedrock/arn:aws:bedrock:us-west-2::foundation-model/"
                                 "cohere.rerank-v3-5:0")
    assert captured["params"].get("aws_region_name") == "us-west-2"


def test_hosted_reranker_passthrough_non_bedrock_model(monkeypatch):
    from stoa.providers import reranker as rr
    captured = {}
    monkeypatch.setattr(rr.litellm, "rerank",
                        lambda **kw: captured.update(kw) or {"results": []})
    rr.HostedReranker("cohere/rerank-english-v3.0", Settings()).rerank("q", _hits(1), top_n=1)
    assert captured["model"] == "cohere/rerank-english-v3.0"  # non-bedrock passes through unchanged


def test_hosted_reranker_gemini_passes_google_api_key():
    from stoa.providers.reranker import HostedReranker
    r = HostedReranker("gemini/some-reranker", Settings(_env_file=None, google_api_key="gk-1"))
    assert r._params("gemini/some-reranker") == {"api_key": "gk-1"}
    # no key configured -> no api_key param (mirrors the openai/anthropic branches)
    r2 = HostedReranker("gemini/some-reranker", Settings(_env_file=None, google_api_key=""))
    assert r2._params("gemini/some-reranker") == {}


def test_hosted_reranker_already_arn_not_doubled(monkeypatch):
    from stoa.providers import reranker as rr
    captured = {}
    monkeypatch.setattr(rr.litellm, "rerank",
                        lambda **kw: captured.update(kw) or {"results": []})
    arn = "bedrock/arn:aws:bedrock:us-west-2::foundation-model/amazon.rerank-v1:0"
    rr.HostedReranker(arn, Settings(aws_region="us-west-2")).rerank("q", _hits(1), top_n=1)
    assert captured["model"] == arn  # an explicit ARN is used verbatim


def test_hosted_reranker_error_raises_unavailable(monkeypatch):
    from stoa.providers import reranker as rr
    def boom(**kw):
        raise RuntimeError("network down")
    monkeypatch.setattr(rr.litellm, "rerank", boom)
    with pytest.raises(rr.RerankerUnavailable):
        rr.HostedReranker("cohere/rerank-english-v3.0", Settings()).rerank("q", _hits(1), top_n=1)


def test_hosted_reranker_mode_from_prefix():
    from stoa.providers.reranker import HostedReranker
    assert HostedReranker("cohere/rerank-english-v3.0", Settings()).mode == "cohere"
    assert HostedReranker("bedrock/amazon.rerank-v1:0", Settings(aws_region="us-west-2")).mode == "bedrock"


def test_hosted_reranker_malformed_response_raises_unavailable(monkeypatch):
    from stoa.providers import reranker as rr
    # litellm returns an out-of-range index → parsing must fail-open, not raise IndexError
    monkeypatch.setattr(rr.litellm, "rerank",
                        lambda **kw: {"results": [{"index": 99, "relevance_score": 0.5}]})
    with pytest.raises(rr.RerankerUnavailable):
        rr.HostedReranker("cohere/rerank-english-v3.0", Settings()).rerank("q", _hits(2), top_n=1)


def test_hosted_reranker_object_shaped_response(monkeypatch):
    from types import SimpleNamespace
    from stoa.providers import reranker as rr
    # Some litellm versions return an object with .results and items with .index/.relevance_score
    resp = SimpleNamespace(results=[SimpleNamespace(index=1, relevance_score=0.8)])
    monkeypatch.setattr(rr.litellm, "rerank", lambda **kw: resp)
    out = rr.HostedReranker("cohere/rerank-english-v3.0", Settings()).rerank("q", _hits(2), top_n=1)
    assert [h.ref_id for h in out] == ["1"]
    assert out[0].score == 0.8


def test_get_reranker_empty_is_none():
    from stoa.providers.reranker import get_reranker
    assert get_reranker("", Settings()) is None
    assert get_reranker(None, Settings()) is None


def test_get_reranker_fake_provider():
    from stoa.providers.reranker import FakeReranker, get_reranker
    # The `fake` LLM provider always yields the deterministic FakeReranker, regardless of model id.
    assert isinstance(get_reranker("local/whatever", Settings(llm_provider="fake")), FakeReranker)


def test_get_reranker_local_prefix():
    from stoa.providers.reranker import LocalReranker, get_reranker
    r = get_reranker("local/ms-marco-MiniLM-L-12-v2", Settings(llm_provider="bedrock"))
    assert isinstance(r, LocalReranker)


def test_get_reranker_hosted_prefixes():
    from stoa.providers.reranker import HostedReranker, get_reranker
    for mid in ("bedrock/amazon.rerank-v1:0", "cohere/rerank-english-v3.0",
                "voyage/rerank-2.5", "jina_ai/jina-reranker-v3"):
        assert isinstance(get_reranker(mid, Settings(llm_provider="bedrock", aws_region="us-west-2")),
                          HostedReranker)


# --- Spend-gate + usage-meter: the HOSTED reranker is billable and capped, like the LLM seam.
# The local/fake rerankers are FREE and stay ungated/unmetered. ------------------------------------

def test_hosted_reranker_checks_spend_before_calling_litellm(monkeypatch):
    """The PRE-call spend-gate fires with task="rerank" BEFORE litellm.rerank — a hard cap rejects a
    hosted rerank before the money is spent, exactly like the LLM dispatch chokepoint."""
    from stoa.api.spend import SpendExceeded, set_spend_gate
    from stoa.providers import reranker as rr

    called = {"litellm": False}
    monkeypatch.setattr(rr.litellm, "rerank",
                        lambda **kw: called.update(litellm=True) or {"results": []})
    seen = {}

    def gate(ctx):
        seen["task"] = ctx.task
        raise SpendExceeded("cap reached")

    set_spend_gate(gate)
    try:
        with pytest.raises(SpendExceeded):
            rr.HostedReranker("cohere/rerank-english-v3.0", Settings()).rerank("q", _hits(3), top_n=2)
    finally:
        set_spend_gate(None)
    assert seen["task"] == "rerank"          # cap-subject-neutral attribution: the bare task string
    assert called["litellm"] is False        # rejected BEFORE the hosted call — no spend


def test_hosted_reranker_records_usage_with_doc_count(monkeypatch):
    """AFTER a successful hosted rerank, a UsageRecord is emitted with task="rerank" and
    input_tokens = the document count (the natural rerank cost driver; rerank isn't token-billed)."""
    from stoa.eval.usage import set_usage_sink
    from stoa.providers import reranker as rr

    monkeypatch.setattr(rr.litellm, "rerank",
                        lambda **kw: {"results": [{"index": 0, "relevance_score": 0.9},
                                                  {"index": 1, "relevance_score": 0.5},
                                                  {"index": 2, "relevance_score": 0.1}]})
    records = []
    set_usage_sink(records.append)
    try:
        rr.HostedReranker("cohere/rerank-english-v3.0", Settings()).rerank("q", _hits(3), top_n=3)
    finally:
        set_usage_sink(None)
    assert len(records) == 1                 # exactly one usage record per hosted rerank call
    rec = records[0]
    assert rec.task == "rerank"
    assert rec.input_tokens == 3             # doc-count proxy: 3 hits in
    assert rec.output_tokens == 0
    assert rec.model_id == "cohere/rerank-english-v3.0"


def test_local_and_fake_rerankers_emit_no_usage(monkeypatch):
    """LocalReranker + FakeReranker are FREE (on-box / deterministic) — they must consult NO gate
    and emit NO UsageRecord, so a capped/metered deployment never charges for a free rerank."""
    from stoa.api.spend import SpendExceeded, set_spend_gate
    from stoa.eval.usage import set_usage_sink
    from stoa.providers.reranker import FakeReranker, LocalReranker

    records = []

    def gate(ctx):  # a consulted gate would reject; if it never fires, the free path is ungated
        raise SpendExceeded("gate must not be consulted for a free reranker")

    set_spend_gate(gate)
    set_usage_sink(records.append)
    try:
        FakeReranker().rerank("q", _hits(3), top_n=2)
        _install_fake_flashrank(monkeypatch, scores_by_text={"t0": 0.1, "t1": 0.9, "t2": 0.5})
        LocalReranker("local/ms-marco-MiniLM-L-12-v2").rerank("q", _hits(3), top_n=2)
    finally:
        set_spend_gate(None)
        set_usage_sink(None)
    assert records == []                     # neither free backend emitted a billable record


def test_spend_exceeded_not_converted_to_reranker_unavailable(monkeypatch):
    """A cap rejection is NOT a provider failure — the fail-open except that raises
    RerankerUnavailable must let SpendExceeded propagate out (it maps to 402, not a degraded note)."""
    from stoa.api.spend import SpendExceeded, set_spend_gate
    from stoa.providers import reranker as rr

    monkeypatch.setattr(rr.litellm, "rerank",
                        lambda **kw: {"results": []})  # never reached; gate rejects first
    set_spend_gate(lambda ctx: (_ for _ in ()).throw(SpendExceeded("cap reached")))
    try:
        with pytest.raises(SpendExceeded):
            rr.HostedReranker("cohere/rerank-english-v3.0", Settings()).rerank("q", _hits(2), top_n=1)
    finally:
        set_spend_gate(None)
