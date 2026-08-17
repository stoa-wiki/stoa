from stoa.config import Settings


def test_model_reranker_defaults_empty():
    assert Settings().model_reranker is None


def test_model_reranker_from_env(monkeypatch):
    monkeypatch.setenv("STOA_MODEL_RERANKER", "local/ms-marco-MiniLM-L-12-v2")
    assert Settings().model_reranker == "local/ms-marco-MiniLM-L-12-v2"
