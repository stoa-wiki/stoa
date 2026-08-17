from stoa.config import Settings
from stoa.providers.models import (
    DEFAULTS, ModelConfig, Task, resolve_model_config,
)


def test_task_enum_has_the_five_pipeline_tasks():
    assert {t.value for t in Task} == {"embed", "describe", "contextualize", "extract", "reconcile", "chat"}


def test_defaults_cover_every_provider_and_task():
    for provider in ("bedrock", "openai", "anthropic", "google", "ollama"):
        assert provider in DEFAULTS
        for task in Task:
            # every task has an entry except anthropic/embed (no embeddings API -> None).
            # google DOES embed (gemini-embedding-001), so its EMBED is a real model, not None.
            if provider == "anthropic" and task is Task.EMBED:
                assert DEFAULTS[provider][task] is None
            else:
                assert DEFAULTS[provider][task]


def test_bedrock_defaults_match_todays_config():
    cfg = resolve_model_config(Settings(_env_file=None, llm_provider="bedrock"))
    assert cfg.model_for(Task.EXTRACT) == "bedrock/us.anthropic.claude-opus-4-8"
    assert cfg.model_for(Task.CHAT) == "bedrock/us.anthropic.claude-opus-4-8"
    assert cfg.model_for(Task.DESCRIBE) == "bedrock/us.anthropic.claude-haiku-4-5-20251001-v1:0"
    assert cfg.model_for(Task.EMBED) == "bedrock/amazon.titan-embed-text-v2:0"


def test_openai_provider_resolves_openai_defaults():
    cfg = resolve_model_config(
        Settings(_env_file=None, llm_provider="openai", openai_api_key="sk-test"))
    assert cfg.model_for(Task.EXTRACT) == "openai/gpt-5.6-sol"
    assert cfg.model_for(Task.RECONCILE) == "openai/gpt-5.6-sol"
    assert cfg.model_for(Task.CHAT) == "openai/gpt-5.6-sol"
    assert cfg.model_for(Task.DESCRIBE) == "openai/gpt-5.4-mini"  # cheap ingest tier stays on 5.4-mini
    assert cfg.model_for(Task.EMBED) == "openai/text-embedding-3-small"


def test_ollama_provider_resolves_local_defaults():
    cfg = resolve_model_config(
        Settings(_env_file=None, llm_provider="ollama",
                 ollama_base_url="http://localhost:11434"))
    assert cfg.model_for(Task.EXTRACT) == "ollama_chat/qwen3:32b"
    assert cfg.model_for(Task.EMBED) == "ollama/bge-m3"


def test_anthropic_embed_falls_back_to_bedrock_titan_when_available():
    cfg = resolve_model_config(
        Settings(_env_file=None, llm_provider="anthropic", anthropic_api_key="sk-ant",
                 aws_region="us-west-2"))
    assert cfg.model_for(Task.EXTRACT) == "anthropic/claude-opus-4-8"
    assert cfg.model_for(Task.EMBED) == "bedrock/amazon.titan-embed-text-v2:0"


def test_per_task_env_override_wins_over_default():
    cfg = resolve_model_config(
        Settings(_env_file=None, llm_provider="bedrock",
                 model_chat="bedrock/us.anthropic.claude-sonnet-4-6"))
    assert cfg.model_for(Task.CHAT) == "bedrock/us.anthropic.claude-sonnet-4-6"
    assert cfg.model_for(Task.EXTRACT) == "bedrock/us.anthropic.claude-opus-4-8"


def test_anthropic_embed_is_empty_sentinel_when_no_region_and_no_fastembed(monkeypatch):
    # anthropic has no embeddings API; with the region blanked AND fastembed NOT importable, the
    # local fallback can't resolve either, so EMBED stays the "" sentinel (get_llm guards this
    # downstream with the actionable error — a lean install still fails loudly with guidance).
    import stoa.providers.models as m
    monkeypatch.setattr(m, "_fastembed_available", lambda: False)
    cfg = resolve_model_config(
        Settings(_env_file=None, llm_provider="anthropic", anthropic_api_key="sk-ant",
                 aws_region=""))
    assert cfg.model_for(Task.EMBED) == ""


def test_anthropic_embed_falls_back_to_local_when_fastembed_available(monkeypatch):
    # anthropic + no region + fastembed IMPORTABLE → the bundled local embedder is auto-selected
    # (invisible, $0, offline) instead of the dead-end "" sentinel. Bedrock Titan still wins when a
    # region IS set (that fallback is tested separately + takes priority).
    import stoa.providers.models as m
    monkeypatch.setattr(m, "_fastembed_available", lambda: True)
    cfg = resolve_model_config(
        Settings(_env_file=None, llm_provider="anthropic", anthropic_api_key="sk-ant",
                 aws_region=""))
    assert cfg.model_for(Task.EMBED) == "local/bge-small-en-v1.5"


def test_bedrock_titan_wins_over_local_when_region_set(monkeypatch):
    # Priority: an explicit Bedrock region (a deliberate Bedrock-reachable signal) keeps Titan as the
    # anthropic embed fallback even when fastembed is importable — don't silently downgrade a user who
    # configured AWS. Local is the fallback ONLY when there's no region.
    import stoa.providers.models as m
    monkeypatch.setattr(m, "_fastembed_available", lambda: True)
    cfg = resolve_model_config(
        Settings(_env_file=None, llm_provider="anthropic", anthropic_api_key="sk-ant",
                 aws_region="us-west-2"))
    assert cfg.model_for(Task.EMBED) == "bedrock/amazon.titan-embed-text-v2:0"


def test_local_embedder_dim_is_none_stamped_lazily():
    # embedder_dim("local/...") is unknown to litellm metadata → None, so BrainEmbedder stamps the
    # real dimension (384) lazily on the first embed (the existing lazy-stamp path).
    assert embedder_dim("local/bge-small-en-v1.5") is None


def test_default_embedder_for_anthropic_is_local_when_fastembed_available(monkeypatch):
    import stoa.providers.models as m
    monkeypatch.setattr(m, "_fastembed_available", lambda: True)
    model, dim = default_embedder(
        Settings(_env_file=None, llm_provider="anthropic", anthropic_api_key="sk-ant", aws_region=""))
    assert model == "local/bge-small-en-v1.5"
    assert dim is None   # stamped lazily on first embed


def test_bedrock_model_id_env_honored_for_strong_tier():
    # A customized STOA_BEDROCK_MODEL_ID must drive the strong inference tier (not be ignored),
    # while DESCRIBE keeps the fast-tier default.
    cfg = resolve_model_config(
        Settings(_env_file=None, llm_provider="bedrock",
                 bedrock_model_id="us.anthropic.claude-sonnet-4-6"))
    assert cfg.model_for(Task.EXTRACT) == "bedrock/us.anthropic.claude-sonnet-4-6"
    assert cfg.model_for(Task.RECONCILE) == "bedrock/us.anthropic.claude-sonnet-4-6"
    assert cfg.model_for(Task.CHAT) == "bedrock/us.anthropic.claude-sonnet-4-6"
    assert cfg.model_for(Task.DESCRIBE) == "bedrock/us.anthropic.claude-haiku-4-5-20251001-v1:0"  # fast tier kept


def test_bedrock_embedding_model_id_env_honored():
    cfg = resolve_model_config(
        Settings(_env_file=None, llm_provider="bedrock",
                 bedrock_embedding_model_id="amazon.titan-embed-text-v1"))
    assert cfg.model_for(Task.EMBED) == "bedrock/amazon.titan-embed-text-v1"


def test_per_task_override_still_wins_over_legacy_bedrock_model_id():
    cfg = resolve_model_config(
        Settings(_env_file=None, llm_provider="bedrock",
                 bedrock_model_id="us.anthropic.claude-sonnet-4-6",
                 model_chat="bedrock/us.anthropic.claude-opus-4-8"))
    assert cfg.model_for(Task.CHAT) == "bedrock/us.anthropic.claude-opus-4-8"  # explicit override wins
    assert cfg.model_for(Task.EXTRACT) == "bedrock/us.anthropic.claude-sonnet-4-6"  # legacy applies


def test_non_bedrock_provider_ignores_legacy_bedrock_fields():
    # openai must NOT be affected by the legacy bedrock_* fields
    cfg = resolve_model_config(
        Settings(_env_file=None, llm_provider="openai", openai_api_key="sk-test",
                 bedrock_model_id="us.anthropic.claude-sonnet-4-6"))
    assert cfg.model_for(Task.EXTRACT) == "openai/gpt-5.6-sol"
    assert cfg.model_for(Task.EMBED) == "openai/text-embedding-3-small"


def test_resolve_carries_bedrock_api_key():
    cfg = resolve_model_config(
        Settings(_env_file=None, llm_provider="bedrock", bedrock_api_key="bk-123"))
    assert cfg.bedrock_api_key == "bk-123"


def test_resolve_bedrock_api_key_empty_when_unset():
    cfg = resolve_model_config(Settings(_env_file=None, llm_provider="bedrock"))
    assert cfg.bedrock_api_key is None


from stoa.providers.models import default_embedder, embedder_dim


def test_embedder_dim_known_models():
    # litellm metadata supplies these offline (verified against real metadata)
    assert embedder_dim("bedrock/amazon.titan-embed-text-v2:0") == 1024
    assert embedder_dim("openai/text-embedding-3-small") == 1536


def test_embedder_dim_unknown_returns_none():
    # bge-m3 / nomic aren't in litellm metadata → None (stamped lazily from the first embed)
    assert embedder_dim("ollama/bge-m3") is None
    assert embedder_dim("ollama/totally-made-up") is None


def test_default_embedder_for_bedrock():
    model, dim = default_embedder(Settings(_env_file=None, llm_provider="bedrock"))
    assert model == "bedrock/amazon.titan-embed-text-v2:0"
    assert dim == 1024


def test_default_embedder_for_fake_is_fake_embedding_dim_unknown():
    # The test provider's embedder isn't a litellm model → dim stamped lazily.
    model, dim = default_embedder(Settings(_env_file=None, llm_provider="fake"))
    assert model == "fake-embedding"
    assert dim is None


def test_default_embedder_honors_per_task_embed_override():
    model, _ = default_embedder(
        Settings(_env_file=None, llm_provider="ollama", model_embed="ollama/bge-m3"))
    assert model == "ollama/bge-m3"


def test_provider_of_derives_provider_from_model_id():
    from stoa.providers.models import provider_of
    assert provider_of("bedrock/us.anthropic.claude-opus-4-8") == "bedrock"
    assert provider_of("openai/gpt-5.5") == "openai"
    assert provider_of("anthropic/claude-opus-4-8") == "anthropic"
    assert provider_of("ollama/bge-m3") == "ollama"
    assert provider_of("ollama_chat/qwen3:32b") == "ollama"   # chat variant maps to ollama
    assert provider_of("") == ""                              # empty/unset → empty
    assert provider_of("gpt-5.5") == "openai"                 # bare id → openai (litellm default)
