import stoa.tokens as tok
from stoa.tokens import count_tokens


def test_counts_a_known_string_for_a_real_model():
    # litellm.token_counter is offline + model-aware for bedrock/openai/ollama.
    n = count_tokens("hello world this is a test", "us.anthropic.claude-opus-4-8")
    assert isinstance(n, int)
    assert 3 <= n <= 12        # ~6 tokens; a sane range, not an exact tokenizer assertion


def test_empty_string_is_zero():
    assert count_tokens("", "us.anthropic.claude-opus-4-8") == 0
    assert count_tokens("", None) == 0


def test_none_model_uses_char_heuristic():
    # No model context → len//4 heuristic. 40 chars → 10.
    assert count_tokens("x" * 40, None) == 10


def test_unknown_model_falls_back_does_not_raise(monkeypatch):
    # If litellm.token_counter blows up on an exotic id, we must degrade, not crash.
    def _boom(*a, **k):
        raise RuntimeError("no tokenizer for this model")
    monkeypatch.setattr(tok, "_litellm_count", _boom)
    n = count_tokens("x" * 40, "some/unknown-model-xyz")
    assert n == 10             # fell back to len//4, no exception


def test_chunk_and_budget_settings_defaults():
    from stoa.config import Settings
    s = Settings(_env_file=None)
    assert s.chunk_target_tokens == 512
    assert s.chunk_overlap_tokens == 64
    assert s.context_budget_tokens == 8000


def test_chunk_settings_env_overridable(monkeypatch):
    from stoa.config import Settings
    monkeypatch.setenv("STOA_CHUNK_TARGET_TOKENS", "768")
    monkeypatch.setenv("STOA_CONTEXT_BUDGET_TOKENS", "16000")
    s = Settings(_env_file=None)
    assert s.chunk_target_tokens == 768
    assert s.context_budget_tokens == 16000
