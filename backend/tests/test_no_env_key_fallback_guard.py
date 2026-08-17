"""The default-off no-env-key-fallback guard, now FAIL-CLOSED (positive allowlist inverted).

A key-stripped tenant provider (blank openai/anthropic/google/bedrock key) whose brain routes a stage to a
provider it carries NO explicit credential for must NOT silently dispatch on the operator's ambient
credentials — neither an env API key (OPENAI_API_KEY/…) NOR the default AWS credential chain (bedrock/IAM =
stoa's Bedrock bill). When ModelConfig.no_env_key_fallback is set, dispatch raises a clean ProviderConfigError
PRE-dispatch (outside the map_litellm_exception try, so it is NOT re-wrapped as a generic 'call failed') for
ANY provider that would dispatch without an explicit credential — the guard PERMITS only (a) genuinely-local
models (ollama/local — no ambient credential, free on the user's own box) and (b) slots where _params_for
attaches an explicit credential (api_key, or aws_bearer_token_bedrock for bedrock-with-a-key). Default off →
byte-identical (a self-hoster keeps litellm's ambient-credential behavior for every provider).
"""
import pytest
from stoa.providers.llm import LiteLLMProvider
from stoa.providers.models import ModelConfig, Task
from stoa.providers.errors import ProviderConfigError


def _cfg(model: str, *, no_env_key_fallback: bool, key: str | None = None,
         bedrock_api_key: str | None = None) -> ModelConfig:
    return ModelConfig(models={t: model for t in Task}, openai_api_key=key,
                       anthropic_api_key=key, google_api_key=key,
                       bedrock_api_key=bedrock_api_key,
                       no_env_key_fallback=no_env_key_fallback)


# ---------------------------------------------------------------------------------------------------
# Default OFF → byte-identical: NOTHING ever raises (a self-hoster keeps litellm's ambient behavior).
# ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("model", [
    "anthropic/claude-opus-4-8", "openai/gpt-5.6-sol", "bedrock/us.anthropic.claude-opus-4-8",
    "bedrock_mantle/openai.gpt-oss-20b", "groq/llama-3.3-70b", "gpt-5.6-sol",
    "ollama_chat/qwen3:32b", "local/bge-small-en-v1.5",
])
def test_default_off_never_raises_for_any_provider(model):
    """no_env_key_fallback=False (the OSS default) → the guard is an immediate no-op for EVERY provider,
    even with a blank key. This is the byte-identical self-host contract (the guard must not perturb it)."""
    p = LiteLLMProvider(_cfg(model, no_env_key_fallback=False), task=Task.EXTRACT)
    p._assert_key_present(model)  # no raise, ever → litellm ambient-credential behavior preserved


# ---------------------------------------------------------------------------------------------------
# Flag ON: the FAIL-CLOSED core. Any provider that would dispatch with NO explicit credential RAISES.
# ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("model,provider", [
    ("bedrock/us.anthropic.claude-opus-4-8", "bedrock"),   # the CRITICAL one: bedrock => stoa's IAM bill
    ("groq/llama-3.3-70b", "groq"),
    ("mistral/mistral-large-latest", "mistral"),
    ("azure/gpt-4o", "azure"),
    ("vertex_ai/gemini-2.5-pro", "vertex_ai"),
    ("cohere/command-r-plus", "cohere"),
    ("deepseek/deepseek-chat", "deepseek"),
    ("anthropic/claude-opus-4-8", "anthropic"),
    ("openai/gpt-5.6-sol", "openai"),
    ("gpt-5.6-sol", "openai"),                              # a BARE id: litellm routes it to openai
])
def test_flag_on_keyless_dispatch_fails_closed(model, provider):
    """RED before the C1 fix for bedrock/groq/mistral/azure/vertex_ai/cohere/deepseek + the bare id (the
    positive-allowlist hole: only openai/anthropic/gemini were guarded, so every other provider BYPASSED it —
    bedrock silently dispatched on stoa's default AWS credential chain). Fail-closed: no explicit credential
    attached → RAISE a clean ProviderConfigError naming the provider (NOT a generic 'call failed' wrap)."""
    p = LiteLLMProvider(_cfg(model, no_env_key_fallback=True), task=Task.EXTRACT)
    with pytest.raises(ProviderConfigError) as ei:
        p._assert_key_present(model)
    msg = str(ei.value).lower()
    assert provider in msg
    assert "call failed" not in msg   # clean nudge → proves it is OUTSIDE the map_litellm_exception try


# ---------------------------------------------------------------------------------------------------
# Flag ON but PERMITTED: an explicit credential is attached (api_key or bedrock bearer) → no raise.
# ---------------------------------------------------------------------------------------------------

def test_flag_on_present_openai_key_passes():
    p = LiteLLMProvider(_cfg("openai/gpt-5.6-sol", no_env_key_fallback=True, key="sk-x"), task=Task.EXTRACT)
    p._assert_key_present("openai/gpt-5.6-sol")  # api_key attached → no raise


def test_flag_on_present_anthropic_key_passes():
    p = LiteLLMProvider(_cfg("anthropic/claude-opus-4-8", no_env_key_fallback=True, key="sk-x"),
                        task=Task.EXTRACT)
    p._assert_key_present("anthropic/claude-opus-4-8")  # api_key attached → no raise


def test_flag_on_bedrock_with_bearer_key_passes():
    """A bedrock slot WITH an explicit bearer token (bedrock_api_key → aws_bearer_token_bedrock) is a real
    per-tenant credential — permit it (the paid-with-a-bearer path). Only keyLESS bedrock (=> stoa's IAM) fails."""
    p = LiteLLMProvider(_cfg("bedrock/us.anthropic.claude-opus-4-8", no_env_key_fallback=True,
                             bedrock_api_key="bk-123"), task=Task.EXTRACT)
    p._assert_key_present("bedrock/us.anthropic.claude-opus-4-8")  # aws_bearer_token_bedrock attached → no raise


# ---------------------------------------------------------------------------------------------------
# Flag ON but EXEMPT: genuinely-local models never reach an ambient provider credential → never raise.
# ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("model", [
    "ollama/bge-m3", "ollama_chat/qwen3:32b", "local/bge-small-en-v1.5", "local",
])
def test_flag_on_local_models_never_raise(model):
    """ollama/local run on the user's OWN box (no ambient API key, no cloud credential), so they are the
    ONE exemption from the fail-closed guard even when the flag is on."""
    p = LiteLLMProvider(_cfg(model, no_env_key_fallback=True), task=Task.EXTRACT)
    p._assert_key_present(model)  # local => no ambient credential to leak => never raise


# ---------------------------------------------------------------------------------------------------
# Mantle hosted path is UNAFFECTED: build_mantle_config leaves no_env_key_fallback=False, so the guard
# short-circuits and stoa intentionally pays (capped + marked-up). Proven here with a Mantle-shaped config;
# the managed red-team asserts it on the real build_mantle_config output too.
# ---------------------------------------------------------------------------------------------------

def test_mantle_shaped_config_flag_off_short_circuits():
    """A Mantle-shaped config (bedrock_mantle/ + bedrock/ titan, NO key, no_env_key_fallback=False) is the
    hosted no-key path where stoa pays on purpose. With the flag off the guard is a no-op for every stage —
    the guard must never break the paid Mantle path."""
    cfg = ModelConfig(
        models={Task.EMBED: "bedrock/amazon.titan-embed-text-v2:0",
                Task.DESCRIBE: "bedrock_mantle/openai.gpt-oss-20b",
                Task.CONTEXTUALIZE: "bedrock_mantle/openai.gpt-oss-20b",
                Task.EXTRACT: "bedrock_mantle/openai.gpt-oss-20b",
                Task.RECONCILE: "bedrock_mantle/openai.gpt-oss-120b",
                Task.CHAT: "bedrock_mantle/openai.gpt-oss-120b"},
        aws_region="us-west-2", no_env_key_fallback=False)
    p = LiteLLMProvider(cfg, task=Task.CHAT)
    for task in Task:
        p._assert_key_present(cfg.model_for(task))  # flag off → no raise anywhere (Mantle pays on purpose)


# ---------------------------------------------------------------------------------------------------
# The bare-id-with-a-key edge: even a tenant WITH an openai key still fails closed on a BARE id, because
# _params_for never key-attaches a bare id (its startswith('openai/') misses it) → it would STILL dispatch
# on the operator's env key. Guide them to the canonical provider/model id instead.
# ---------------------------------------------------------------------------------------------------

def test_flag_on_bare_id_even_with_openai_key_fails_closed():
    p = LiteLLMProvider(_cfg("gpt-5.6-sol", no_env_key_fallback=True, key="sk-x"), task=Task.EXTRACT)
    with pytest.raises(ProviderConfigError) as ei:
        p._assert_key_present("gpt-5.6-sol")
    assert "openai" in str(ei.value).lower()
    assert "call failed" not in str(ei.value).lower()
