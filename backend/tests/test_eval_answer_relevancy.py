import math

from stoa.eval.judge import Judge, JudgeVerdict


class _StubLLM:
    def __init__(self, payload: str):
        self.payload = payload
        self.calls = 0
    def complete(self, prompt: str) -> str:
        self.calls += 1
        return self.payload


class _StubEmbedder:
    """Deterministic embedder: identical text → identical vector; different text → orthogonal-ish.
    Lets us assert relevancy ≈ 1.0 when generated questions equal the original."""
    def embed(self, text: str) -> list[float]:
        import hashlib
        h = hashlib.sha256(text.strip().lower().encode()).digest()
        return [b / 255.0 for b in h[:8]]


def test_answer_relevancy_high_when_questions_match(tmp_path):
    # The judge generates 1 question equal to the original → cosine 1.0.
    stub = _StubLLM('{"questions": ["Where is Acme based?"], "noncommittal": false}')
    j = Judge(llm=stub, cache_dir=str(tmp_path), n_runs=1)
    v = j.answer_relevancy(question="Where is Acme based?",
                           answer="Acme is based in Seattle.",
                           embedder=_StubEmbedder())
    assert isinstance(v, JudgeVerdict)
    assert v.score > 0.99


def test_answer_relevancy_zero_when_noncommittal(tmp_path):
    # An evasive answer flagged noncommittal → 0.0 regardless of cosine.
    stub = _StubLLM('{"questions": ["Where is Acme based?"], "noncommittal": true}')
    j = Judge(llm=stub, cache_dir=str(tmp_path), n_runs=1)
    v = j.answer_relevancy(question="Where is Acme based?",
                           answer="I don't have enough information.",
                           embedder=_StubEmbedder())
    assert v.score == 0.0


def test_answer_relevancy_parse_failure_is_nan(tmp_path):
    stub = _StubLLM("not json at all")
    j = Judge(llm=stub, cache_dir=str(tmp_path), n_runs=1)
    v = j.answer_relevancy(question="q", answer="a", embedder=_StubEmbedder())
    assert math.isnan(v.score)
    assert list(tmp_path.glob("relevancy-*.json")) == []   # unparseable → not cached


def test_answer_relevancy_embed_failure_is_nan(tmp_path):
    # A well-formed LLM verdict but an embedder that raises → NaN, never a crash (resiliency).
    class _RaisingEmbedder:
        def embed(self, text: str) -> list[float]:
            raise RuntimeError("embed provider down (e.g. Bedrock 429)")

    stub = _StubLLM('{"questions": ["Where is Acme based?"], "noncommittal": false}')
    j = Judge(llm=stub, cache_dir=str(tmp_path), n_runs=1)
    v = j.answer_relevancy(question="Where is Acme based?",
                           answer="Acme is based in Seattle.",
                           embedder=_RaisingEmbedder())
    assert math.isnan(v.score)
    assert v.detail == {"embed_error": True}
