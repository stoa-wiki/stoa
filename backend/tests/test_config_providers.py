from stoa.config import Settings


def test_llm_provider_accepts_all_builtin_providers():
    for p in ("fake", "bedrock", "openai", "anthropic", "google", "ollama"):
        assert Settings(_env_file=None, llm_provider=p).llm_provider == p


def test_new_credential_fields_default_empty():
    s = Settings(_env_file=None)
    assert s.openai_api_key == ""
    assert s.anthropic_api_key == ""
    assert s.google_api_key == ""
    assert s.ollama_base_url == ""


def test_per_task_overrides_default_none():
    s = Settings(_env_file=None)
    assert s.model_chat is None
    assert s.model_embed is None


def test_provider_fields_read_from_env(monkeypatch):
    monkeypatch.setenv("STOA_OPENAI_API_KEY", "sk-xyz")
    monkeypatch.setenv("STOA_MODEL_CHAT", "openai/gpt-5.5")
    s = Settings(_env_file=None)
    assert s.openai_api_key == "sk-xyz"
    assert s.model_chat == "openai/gpt-5.5"


def test_bedrock_api_key_defaults_empty_and_reads_env(monkeypatch):
    assert Settings(_env_file=None).bedrock_api_key == ""
    monkeypatch.setenv("STOA_BEDROCK_API_KEY", "bedrock-bearer-xyz")
    assert Settings(_env_file=None).bedrock_api_key == "bedrock-bearer-xyz"
