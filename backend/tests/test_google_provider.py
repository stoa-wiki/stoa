"""Google (Gemini) as a first-class LLM provider — purely additive over the existing
provider-agnostic LiteLLM plumbing. These tests mirror the openai/anthropic sibling tests:
the DEFAULTS block, per-task resolution, api_key pass-through in _params_for, the registry
resolving STOA_LLM_PROVIDER=google, configured_providers detection, and cred redaction. No
network — litellm is mocked at the SDK boundary and no real Google key is used."""
from unittest import mock

from stoa.config import Settings
from stoa.providers.llm import LiteLLMProvider
from stoa.providers.models import DEFAULTS, ModelConfig, Task, resolve_model_config


# --- DEFAULTS["google"] --------------------------------------------------------------------------

def test_google_defaults_cover_all_six_tasks_with_gemini_ids():
    """DEFAULTS["google"] has an entry for every Task, each a litellm `gemini/` id."""
    g = DEFAULTS["google"]
    for task in Task:
        assert task in g, f"google default missing task {task}"
        assert g[task] and g[task].startswith("gemini/"), (task, g[task])


def test_google_embed_is_a_real_model_not_none():
    """Unlike Anthropic (no embeddings API → None + fallback), Google HAS embeddings, so EMBED is a
    REAL model — no embedder-fallback path applies."""
    assert DEFAULTS["google"][Task.EMBED] == "gemini/gemini-embedding-001"
    assert DEFAULTS["google"][Task.EMBED] is not None


def test_google_locked_defaults_match_the_spec():
    g = DEFAULTS["google"]
    assert g[Task.EMBED] == "gemini/gemini-embedding-001"
    assert g[Task.DESCRIBE] == "gemini/gemini-flash-lite-latest"
    assert g[Task.CONTEXTUALIZE] == "gemini/gemini-flash-lite-latest"
    assert g[Task.EXTRACT] == "gemini/gemini-pro-latest"
    assert g[Task.RECONCILE] == "gemini/gemini-pro-latest"
    assert g[Task.CHAT] == "gemini/gemini-pro-latest"


def test_google_contextualize_matches_describe_cheap_tier():
    assert DEFAULTS["google"][Task.CONTEXTUALIZE] == DEFAULTS["google"][Task.DESCRIBE]


# --- config.py: STOA_GOOGLE_API_KEY --------------------------------------------------------------

def test_google_api_key_defaults_empty_and_reads_env(monkeypatch):
    assert Settings(_env_file=None).google_api_key == ""
    monkeypatch.setenv("STOA_GOOGLE_API_KEY", "g-secret-xyz")
    assert Settings(_env_file=None).google_api_key == "g-secret-xyz"


# --- resolve_model_config populates google_api_key + resolves gemini ids -------------------------

def test_resolve_carries_google_api_key():
    cfg = resolve_model_config(
        Settings(_env_file=None, llm_provider="google", google_api_key="g-123"))
    assert cfg.google_api_key == "g-123"


def test_resolve_google_api_key_none_when_unset():
    cfg = resolve_model_config(Settings(_env_file=None, llm_provider="google"))
    assert cfg.google_api_key is None


def test_google_provider_resolves_gemini_defaults():
    cfg = resolve_model_config(
        Settings(_env_file=None, llm_provider="google", google_api_key="g-test"))
    assert cfg.model_for(Task.EXTRACT) == "gemini/gemini-pro-latest"
    assert cfg.model_for(Task.RECONCILE) == "gemini/gemini-pro-latest"
    assert cfg.model_for(Task.CHAT) == "gemini/gemini-pro-latest"
    assert cfg.model_for(Task.DESCRIBE) == "gemini/gemini-flash-lite-latest"
    assert cfg.model_for(Task.EMBED) == "gemini/gemini-embedding-001"


# --- ModelConfig field default -------------------------------------------------------------------

def test_model_config_google_api_key_defaults_none():
    cfg = ModelConfig(models={t: "gemini/gemini-pro-latest" for t in Task})
    assert cfg.google_api_key is None


# --- _params_for: api_key pass-through for gemini/ ----------------------------------------------

def _google_cfg(**over):
    models = {t: "gemini/gemini-pro-latest" for t in Task}
    models[Task.EMBED] = "gemini/gemini-embedding-001"
    models.update(over.pop("models", {}))
    return ModelConfig(models=models, **over)


def test_params_for_attaches_google_api_key_when_set():
    llm = LiteLLMProvider(_google_cfg(google_api_key="g-abc"))
    assert llm._params_for("gemini/gemini-pro-latest") == {"api_key": "g-abc"}
    assert llm._params_for("gemini/gemini-embedding-001") == {"api_key": "g-abc"}


def test_params_for_gemini_is_byte_identical_when_key_unset():
    """With google_api_key unset, `_params_for` returns EXACTLY {} for a gemini/ model — no api_key
    key sneaks in (byte-identical to a no-cred dispatch)."""
    llm = LiteLLMProvider(_google_cfg())  # no google_api_key
    assert llm._params_for("gemini/gemini-pro-latest") == {}


def test_params_for_gemini_does_not_disturb_other_providers():
    """Setting google_api_key must not attach an api_key to a non-gemini model."""
    llm = LiteLLMProvider(_google_cfg(models={Task.CHAT: "openai/gpt-5.5"},
                                      google_api_key="g-abc"))
    assert "api_key" not in llm._params_for("openai/gpt-5.5")  # no openai key configured


def test_stream_passes_google_api_key_through_to_litellm():
    cfg = _google_cfg(models={Task.CHAT: "gemini/gemini-pro-latest"}, google_api_key="g-abc")
    llm = LiteLLMProvider(cfg).for_task(Task.CHAT)

    def _delta(text):
        return mock.Mock(choices=[mock.Mock(delta=mock.Mock(content=text))])

    with mock.patch("stoa.providers.llm.litellm.completion",
                    return_value=iter([_delta("hi")])) as comp:
        list(llm.stream("p"))
    _, kwargs = comp.call_args
    assert kwargs["model"] == "gemini/gemini-pro-latest"
    assert kwargs["api_key"] == "g-abc"


# --- registry: STOA_LLM_PROVIDER=google resolves a LiteLLMProvider -------------------------------

def test_registry_resolves_google_without_unknown_provider_error():
    from stoa.providers import registry
    llm = registry.build_llm(
        Settings(_env_file=None, llm_provider="google", google_api_key="g-test"))
    assert isinstance(llm, LiteLLMProvider)
    # embed-guard passes because google EMBED is a REAL model (not the "" sentinel).
    assert llm.embedding_model_id == "gemini/gemini-embedding-001"
    assert llm.inference_model_id == "gemini/gemini-pro-latest"


def test_get_llm_returns_litellm_provider_for_google():
    from stoa.providers.llm import get_llm
    llm = get_llm(Settings(_env_file=None, llm_provider="google", google_api_key="g-test"))
    assert isinstance(llm, LiteLLMProvider)
    assert llm.inference_model_id == "gemini/gemini-pro-latest"


# --- validate_provider threads the google key ---------------------------------------------------

def test_validate_provider_google_chat_ok():
    from stoa.providers.validate import validate_provider
    resp = mock.Mock(choices=[mock.Mock(message=mock.Mock(content="ok"))])
    with mock.patch("stoa.providers.llm.litellm.completion", return_value=resp) as comp:
        ok, msg, models = validate_provider(provider="google", model="gemini/gemini-pro-latest",
                                            mode="chat", creds={"google_api_key": "g-x"})
    assert ok is True
    assert msg == "Connected — reachable."
    _, kwargs = comp.call_args
    assert kwargs["api_key"] == "g-x"   # the google key rode the ModelConfig into dispatch


# --- settings_store: configured_providers + _CRED_FIELDS (redaction/masking) --------------------

class _NoDbSession:
    """Return a blank InstanceSettings row so effective == env (no DB overlay, no INSERT)."""
    def get(self, *_a, **_k):
        from stoa.models import InstanceSettings
        return InstanceSettings(id=1)


def test_configured_providers_includes_google_when_key_set():
    from stoa.settings_store import configured_providers
    env = Settings(_env_file=None, google_api_key="g-configured")
    provs = configured_providers(env, _NoDbSession())
    assert "google" in provs


def test_configured_providers_excludes_google_when_key_absent():
    from stoa.settings_store import configured_providers
    env = Settings(_env_file=None)
    assert "google" not in configured_providers(env, _NoDbSession())


def test_google_api_key_is_a_redacted_cred_field():
    """google_api_key is a CREDENTIAL field → redacted (masked) on read, never serialized plain."""
    from stoa.settings_store import _CRED_FIELDS
    assert "google_api_key" in _CRED_FIELDS


def test_redacted_view_emits_google_set_flag_never_the_secret():
    import json

    from stoa.models import InstanceSettings
    from stoa.settings_store import redacted_view
    row = InstanceSettings(id=1)
    row.google_api_key = "g-super-secret"
    view = redacted_view(row)
    assert view["google_api_key_set"] is True
    assert "g-super-secret" not in json.dumps(view)


# --- ValidateProviderRequest carries google_api_key ---------------------------------------------

def test_validate_provider_request_accepts_google_api_key():
    from stoa.api.schemas import ValidateProviderRequest
    req = ValidateProviderRequest(provider="google", model="gemini/gemini-pro-latest",
                                  google_api_key="g-key")
    assert req.google_api_key == "g-key"
