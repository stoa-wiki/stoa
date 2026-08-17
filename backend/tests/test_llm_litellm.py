"""LiteLLMProvider unit tests. litellm is mocked at the SDK boundary (litellm.completion /
litellm.embedding) — no network. We assert the provider builds the right per-task model string,
routes embed vs chat correctly, streams text deltas, and maps errors to typed ProviderErrors."""
from unittest import mock

import pytest

from stoa.providers.errors import ProviderAuthError, ProviderUnavailableError
from stoa.providers.llm import LiteLLMProvider
from stoa.providers.models import ModelConfig, Task


def _cfg(**over):
    models = {
        Task.EMBED: "bedrock/amazon.titan-embed-text-v2:0",
        Task.DESCRIBE: "bedrock/us.anthropic.claude-haiku-4-5",
        Task.EXTRACT: "bedrock/us.anthropic.claude-opus-4-8",
        Task.RECONCILE: "bedrock/us.anthropic.claude-opus-4-8",
        Task.CHAT: "bedrock/us.anthropic.claude-opus-4-8",
    }
    models.update(over.pop("models", {}))
    return ModelConfig(models=models, aws_region="us-west-2", **over)


def _delta(text):
    chunk = mock.Mock()
    chunk.choices = [mock.Mock(delta=mock.Mock(content=text))]
    return chunk


def test_model_ids_report_the_chat_and_embed_defaults():
    llm = LiteLLMProvider(_cfg())
    assert llm.inference_model_id == "bedrock/us.anthropic.claude-opus-4-8"
    assert llm.embedding_model_id == "bedrock/amazon.titan-embed-text-v2:0"


def test_for_task_binds_inference_model_id_to_that_task():
    llm = LiteLLMProvider(_cfg())
    assert llm.for_task(Task.DESCRIBE).inference_model_id == \
        "bedrock/us.anthropic.claude-haiku-4-5"
    assert llm.for_task(Task.EXTRACT).inference_model_id == \
        "bedrock/us.anthropic.claude-opus-4-8"


def test_stream_yields_text_deltas_and_uses_the_task_model():
    llm = LiteLLMProvider(_cfg()).for_task(Task.EXTRACT)
    with mock.patch("stoa.providers.llm.litellm.completion",
                    return_value=iter([_delta("A "), _delta("graph."), _delta(None)])) as comp:
        out = list(llm.stream("hello"))
    assert out == ["A ", "graph."]
    _, kwargs = comp.call_args
    assert kwargs["model"] == "bedrock/us.anthropic.claude-opus-4-8"
    assert kwargs["stream"] is True
    assert kwargs["messages"] == [{"role": "user", "content": "hello"}]


def _message(text):
    # A non-streaming litellm response: one choice carrying a .message.content string.
    return mock.Mock(choices=[mock.Mock(message=mock.Mock(content=text))])


def test_complete_makes_a_non_streaming_call_and_returns_stripped_text():
    # complete() no longer drains stream(); it makes a direct (non-streaming) litellm.completion
    # call so usage can be emitted, and returns the message text stripped (all callers normalize).
    llm = LiteLLMProvider(_cfg())
    with mock.patch("stoa.providers.llm.litellm.completion",
                    return_value=_message("  one two  ")) as comp:
        assert llm.complete("p") == "one two"
    _, kwargs = comp.call_args
    assert "stream" not in kwargs                 # NOT a streaming call
    assert kwargs["messages"] == [{"role": "user", "content": "p"}]


def test_embed_calls_litellm_embedding_with_embed_model():
    llm = LiteLLMProvider(_cfg())
    resp = {"data": [{"embedding": [0.1, 0.2, 0.3]}]}
    with mock.patch("stoa.providers.llm.litellm.embedding", return_value=resp) as emb:
        out = llm.embed("text")
    assert out == [0.1, 0.2, 0.3]
    _, kwargs = emb.call_args
    assert kwargs["model"] == "bedrock/amazon.titan-embed-text-v2:0"
    assert kwargs["input"] == ["text"]


def test_credentials_are_passed_through_for_openai():
    cfg = _cfg(models={Task.CHAT: "openai/gpt-5.5"}, openai_api_key="sk-xyz")
    llm = LiteLLMProvider(cfg).for_task(Task.CHAT)
    with mock.patch("stoa.providers.llm.litellm.completion",
                    return_value=iter([_delta("hi")])) as comp:
        list(llm.stream("p"))
    _, kwargs = comp.call_args
    assert kwargs["api_key"] == "sk-xyz"


def test_ollama_base_url_passed_through():
    cfg = _cfg(models={Task.CHAT: "ollama_chat/qwen3:8b"},
               ollama_base_url="http://localhost:11434")
    llm = LiteLLMProvider(cfg).for_task(Task.CHAT)
    with mock.patch("stoa.providers.llm.litellm.completion",
                    return_value=iter([_delta("hi")])) as comp:
        list(llm.stream("p"))
    _, kwargs = comp.call_args
    assert kwargs["api_base"] == "http://localhost:11434"


def test_ollama_call_falls_back_to_localhost_when_unconfigured_on_bare_metal(monkeypatch):
    """With no operator-configured base URL (config default now ""), a real Ollama call must still
    target a sensible default so it works with nothing set — the fallback lives at the call site,
    not in config. On bare metal (NOT in a container) that default is localhost."""
    import stoa.providers.llm as llm_mod
    from stoa.providers.models import ModelConfig, Task

    monkeypatch.setattr(llm_mod, "_in_docker_container", lambda: False)
    cfg = ModelConfig(models={t: "ollama_chat/qwen3:8b" for t in Task}, ollama_base_url=None)
    llm = llm_mod.LiteLLMProvider(cfg)
    assert llm._params_for("ollama_chat/qwen3:8b")["api_base"] == "http://localhost:11434"
    assert llm._base_url_for("ollama_chat/qwen3:8b") == "http://localhost:11434"


def test_ollama_fallback_uses_host_docker_internal_inside_container(monkeypatch):
    """THE FIX: inside the `docker compose up` container `localhost` is the container itself, so the
    host's Ollama is unreachable at localhost. An unconfigured Ollama call must fall back to the
    Docker host alias host.docker.internal — so selecting Ollama 'just works' without the user ever
    setting STOA_OLLAMA_BASE_URL."""
    import stoa.providers.llm as llm_mod
    from stoa.providers.models import ModelConfig, Task

    monkeypatch.setattr(llm_mod, "_in_docker_container", lambda: True)
    cfg = ModelConfig(models={t: "ollama_chat/qwen3:8b" for t in Task}, ollama_base_url=None)
    llm = llm_mod.LiteLLMProvider(cfg)
    assert llm._params_for("ollama_chat/qwen3:8b")["api_base"] == "http://host.docker.internal:11434"
    assert llm._base_url_for("ollama_chat/qwen3:8b") == "http://host.docker.internal:11434"


def test_ollama_call_uses_configured_base_url_when_set():
    from stoa.providers.llm import LiteLLMProvider
    from stoa.providers.models import ModelConfig, Task

    cfg = ModelConfig(models={t: "ollama_chat/qwen3:8b" for t in Task},
                      ollama_base_url="http://gpu-box:11434")
    llm = LiteLLMProvider(cfg)
    assert llm._params_for("ollama_chat/qwen3:8b")["api_base"] == "http://gpu-box:11434"
    assert llm._base_url_for("ollama_chat/qwen3:8b") == "http://gpu-box:11434"


def test_explicit_ollama_base_url_wins_over_docker_default(monkeypatch):
    """An explicit STOA_OLLAMA_BASE_URL ALWAYS wins — the Docker-aware value is only the empty-value
    fallback, never an override. Even inside a container an operator-set URL is honored verbatim."""
    import stoa.providers.llm as llm_mod
    from stoa.providers.models import ModelConfig, Task

    monkeypatch.setattr(llm_mod, "_in_docker_container", lambda: True)
    cfg = ModelConfig(models={t: "ollama_chat/qwen3:8b" for t in Task},
                      ollama_base_url="http://gpu-box:11434")
    llm = llm_mod.LiteLLMProvider(cfg)
    assert llm._params_for("ollama_chat/qwen3:8b")["api_base"] == "http://gpu-box:11434"
    assert llm._base_url_for("ollama_chat/qwen3:8b") == "http://gpu-box:11434"


def test_default_ollama_base_url_resolves_per_environment(monkeypatch):
    """The fallback resolver is the single source of truth for both call-site helpers: localhost on
    bare metal, host.docker.internal inside a container."""
    import stoa.providers.llm as llm_mod

    monkeypatch.setattr(llm_mod, "_in_docker_container", lambda: False)
    assert llm_mod._default_ollama_base_url() == "http://localhost:11434"
    monkeypatch.setattr(llm_mod, "_in_docker_container", lambda: True)
    assert llm_mod._default_ollama_base_url() == "http://host.docker.internal:11434"


def test_in_docker_container_detects_dockerenv_marker(monkeypatch):
    """Container detection keys off /.dockerenv — the standard marker Docker writes into every
    container it starts (no env var to set, no daemon to query)."""
    import stoa.providers.llm as llm_mod

    monkeypatch.setattr(llm_mod.os.path, "exists", lambda p: p == "/.dockerenv")
    assert llm_mod._in_docker_container() is True
    monkeypatch.setattr(llm_mod.os.path, "exists", lambda p: False)
    assert llm_mod._in_docker_container() is False


def test_stream_maps_auth_exception_to_provider_auth_error():
    llm = LiteLLMProvider(_cfg(models={Task.CHAT: "openai/gpt-5.5"}, openai_api_key="bad"))
    boom = type("AuthenticationError", (Exception,), {})()
    boom.status_code = 401
    with mock.patch("stoa.providers.llm.litellm.completion", side_effect=boom):
        with pytest.raises(ProviderAuthError):
            list(llm.stream("p"))


def test_embed_maps_connection_error_to_unavailable():
    llm = LiteLLMProvider(_cfg(models={Task.EMBED: "ollama/bge-m3"},
                               ollama_base_url="http://localhost:11434"))
    boom = type("APIConnectionError", (Exception,), {})()
    with mock.patch("stoa.providers.llm.litellm.embedding", side_effect=boom):
        with pytest.raises(ProviderUnavailableError) as exc:
            llm.embed("x")
    # The Ollama base URL IS named for an Ollama failure (actionable for a local endpoint).
    assert "11434" in str(exc.value)


def test_bedrock_error_does_not_leak_the_ollama_base_url():
    # Regression: a Bedrock embed failure must NOT misattribute the (default) Ollama base URL —
    # there's no user-set Bedrock endpoint, so the message names no URL.
    llm = LiteLLMProvider(_cfg(models={Task.EMBED: "bedrock/amazon.titan-embed-text-v2:0"},
                               ollama_base_url="http://localhost:11434"))
    boom = type("APIConnectionError", (Exception,), {})()
    with mock.patch("stoa.providers.llm.litellm.embedding", side_effect=boom):
        with pytest.raises(ProviderUnavailableError) as exc:
            llm.embed("x")
    msg = str(exc.value)
    assert "11434" not in msg and "localhost" not in msg  # no Ollama URL on a Bedrock error
    assert "bedrock" in msg.lower()


def test_get_llm_returns_litellm_provider_for_bedrock():
    from stoa.config import Settings
    from stoa.providers.llm import LiteLLMProvider, get_llm
    llm = get_llm(Settings(_env_file=None, llm_provider="bedrock"))
    assert isinstance(llm, LiteLLMProvider)
    assert llm.inference_model_id == "bedrock/us.anthropic.claude-opus-4-8"
    assert llm.embedding_model_id == "bedrock/amazon.titan-embed-text-v2:0"


def test_get_llm_still_returns_fake_by_default():
    from stoa.config import Settings
    from stoa.providers.llm import FakeLLM, get_llm
    assert isinstance(get_llm(Settings(_env_file=None)), FakeLLM)


def test_get_llm_raises_config_error_when_anthropic_has_no_embedder(monkeypatch):
    import stoa.providers.models as pm
    from stoa.config import Settings
    from stoa.providers.errors import ProviderConfigError
    from stoa.providers.llm import get_llm
    # Force the local-embedder extra absent (deterministic regardless of the dev env): with no region
    # AND no fastembed, the anthropic embed stays the "" sentinel and get_llm fails loudly.
    monkeypatch.setattr(pm, "_fastembed_available", lambda: False)
    # Anthropic inference + NO region (so the Titan fallback can't resolve) + no embed override
    with pytest.raises(ProviderConfigError) as exc:
        get_llm(Settings(_env_file=None, llm_provider="anthropic",
                         anthropic_api_key="sk-ant", aws_region=""))
    assert "embed" in str(exc.value).lower()
    assert "embedder-local" in str(exc.value)   # names the extra to install (actionable)


def test_bedrock_api_key_passed_through_when_set():
    cfg = _cfg(bedrock_api_key="bk-123")
    llm = LiteLLMProvider(cfg).for_task(Task.CHAT)
    with mock.patch("stoa.providers.llm.litellm.completion",
                    return_value=iter([_delta("hi")])) as comp:
        list(llm.stream("p"))
    _, kwargs = comp.call_args
    assert kwargs["aws_bearer_token_bedrock"] == "bk-123"


def test_bedrock_api_key_absent_when_unset_falls_back_to_credential_chain():
    llm = LiteLLMProvider(_cfg()).for_task(Task.CHAT)  # no bedrock_api_key
    with mock.patch("stoa.providers.llm.litellm.completion",
                    return_value=iter([_delta("hi")])) as comp:
        list(llm.stream("p"))
    _, kwargs = comp.call_args
    assert "aws_bearer_token_bedrock" not in kwargs   # → default AWS chain (profile/env/role)
    assert kwargs["aws_region_name"] == "us-west-2"


def test_for_embedder_overrides_the_embed_model():
    llm = LiteLLMProvider(_cfg())  # default EMBED = bedrock titan
    bound = llm.for_embedder("openai/text-embedding-3-small")
    assert bound.embedding_model_id == "openai/text-embedding-3-small"
    resp = {"data": [{"embedding": [0.1, 0.2]}]}
    with mock.patch("stoa.providers.llm.litellm.embedding", return_value=resp) as emb:
        out = bound.embed("text")
    assert out == [0.1, 0.2]
    _, kwargs = emb.call_args
    assert kwargs["model"] == "openai/text-embedding-3-small"


def test_for_embedder_none_keeps_the_config_default():
    llm = LiteLLMProvider(_cfg())
    assert llm.for_embedder(None).embedding_model_id == "bedrock/amazon.titan-embed-text-v2:0"


def test_for_embedder_preserves_inference_task_binding():
    # embedder override must not disturb which model complete()/stream() use
    llm = LiteLLMProvider(_cfg()).for_task(Task.DESCRIBE)
    bound = llm.for_embedder("openai/text-embedding-3-small")
    assert bound.inference_model_id == "bedrock/us.anthropic.claude-haiku-4-5"  # still DESCRIBE
    assert bound.embedding_model_id == "openai/text-embedding-3-small"


def test_with_task_overrides_merges_into_model_map():
    llm = LiteLLMProvider(_cfg())
    bound = llm.with_task_overrides({Task.CHAT: "openai/gpt-5.5"})
    assert bound.for_task(Task.CHAT).inference_model_id == "openai/gpt-5.5"
    assert bound.for_task(Task.EXTRACT).inference_model_id == "bedrock/us.anthropic.claude-opus-4-8"


def test_with_task_overrides_empty_returns_equivalent():
    llm = LiteLLMProvider(_cfg())
    assert llm.with_task_overrides({}).for_task(Task.CHAT).inference_model_id == \
        llm.for_task(Task.CHAT).inference_model_id


# ---------------------------------------------------------------------------------------------------
# The additive, inert `api_base` seam. Default unset → byte-identical params for
# bedrock/openai/anthropic; Ollama's own base-url path is untouched. Set → applied for non-Ollama.
# ---------------------------------------------------------------------------------------------------

def test_model_config_api_base_defaults_none():
    """ModelConfig gains an optional `api_base`; the default is None (unset), so the single-user engine
    never carries a custom endpoint unless a deployment layer sets one (byte-identical default)."""
    cfg = ModelConfig(models={t: "openai/gpt-5.5" for t in Task})
    assert cfg.api_base is None


def test_params_for_api_base_unset_is_byte_identical():
    """With api_base UNSET (the OSS default), `_params_for` returns EXACTLY today's dict for
    bedrock/openai/anthropic — the byte-identical single-user proof (no `api_base` key appears)."""
    llm = LiteLLMProvider(_cfg(openai_api_key="sk-o", anthropic_api_key="sk-a",
                               bedrock_api_key="bk-1"))
    # bedrock: region + bearer, and NO api_base key
    assert llm._params_for("bedrock/us.anthropic.claude-opus-4-8") == {
        "aws_region_name": "us-west-2", "aws_bearer_token_bedrock": "bk-1"}
    # openai: api_key only, NO api_base key
    assert llm._params_for("openai/gpt-5.5") == {"api_key": "sk-o"}
    # anthropic: api_key only, NO api_base key
    assert llm._params_for("anthropic/claude-opus-4-8") == {"api_key": "sk-a"}

    # And with NO creds set (default AWS chain), bedrock stays byte-identical too.
    bare = LiteLLMProvider(_cfg())
    assert bare._params_for("bedrock/us.anthropic.claude-opus-4-8") == {"aws_region_name": "us-west-2"}
    assert bare._params_for("openai/gpt-5.5") == {}   # no key configured → empty, unchanged


def test_params_for_api_base_set_applies_to_non_ollama_providers():
    """A configured api_base is applied (as litellm's `api_base`) for non-Ollama providers — the
    managed private-inference hook. Proven for bedrock, openai, anthropic."""
    url = "https://private-inference.example.com"
    llm = LiteLLMProvider(_cfg(openai_api_key="sk-o", anthropic_api_key="sk-a", api_base=url))
    assert llm._params_for("bedrock/us.anthropic.claude-opus-4-8")["api_base"] == url
    assert llm._params_for("openai/gpt-5.5")["api_base"] == url
    assert llm._params_for("anthropic/claude-opus-4-8")["api_base"] == url
    # A `bedrock_mantle/`-prefixed model also carries the endpoint.
    assert llm._params_for("bedrock_mantle/openai.gpt-oss-20b")["api_base"] == url


def test_params_for_api_base_does_not_disturb_ollama():
    """Ollama owns its own base-url logic (ollama_base_url / localhost fallback); a set `api_base` must
    NOT override it — the seam is for the OTHER providers only (locked: 'for non-Ollama providers')."""
    llm = LiteLLMProvider(_cfg(models={Task.CHAT: "ollama_chat/qwen3:8b"},
                               ollama_base_url="http://gpu-box:11434",
                               api_base="https://should-not-win.example"))
    params = llm._params_for("ollama_chat/qwen3:8b")
    assert params["api_base"] == "http://gpu-box:11434"  # ollama's own URL wins, api_base ignored


def test_stream_passes_api_base_through_to_litellm_when_set():
    """End-to-end at the dispatch boundary: with api_base set, litellm.completion is called WITH that
    api_base (so a private/OpenAI-compatible endpoint is actually reached)."""
    url = "https://private-inference.example.com"
    cfg = _cfg(models={Task.CHAT: "openai/gpt-5.5"}, openai_api_key="sk-o", api_base=url)
    llm = LiteLLMProvider(cfg).for_task(Task.CHAT)
    with mock.patch("stoa.providers.llm.litellm.completion",
                    return_value=iter([_delta("hi")])) as comp:
        list(llm.stream("p"))
    _, kwargs = comp.call_args
    assert kwargs["api_base"] == url


def test_stream_omits_api_base_when_unset_byte_identical():
    """With api_base unset, litellm.completion is called WITHOUT any api_base kwarg for openai — the
    byte-identical single-user dispatch (no stray endpoint override sneaks in)."""
    cfg = _cfg(models={Task.CHAT: "openai/gpt-5.5"}, openai_api_key="sk-o")
    llm = LiteLLMProvider(cfg).for_task(Task.CHAT)
    with mock.patch("stoa.providers.llm.litellm.completion",
                    return_value=iter([_delta("hi")])) as comp:
        list(llm.stream("p"))
    _, kwargs = comp.call_args
    assert "api_base" not in kwargs


# --- local/ embed dispatch to the bundled fastembed ONNX embedder (NOT litellm) --------------

def test_embed_with_local_model_delegates_to_local_embedder_not_litellm(monkeypatch):
    """A `local/` embed model must branch AWAY from litellm.embedding to the bundled LocalEmbedder —
    fastembed doesn't ride litellm. litellm.embedding must NOT be called on this path."""
    from stoa.providers import local_embedder as le

    class _Stub:
        def __init__(self, model_id):
            self.model_id = model_id
        def embed(self, text):
            return [0.5] * 384

    monkeypatch.setattr(le, "get_local_embedder", lambda mid: _Stub(mid))
    llm = LiteLLMProvider(_cfg()).for_embedder("local/bge-small-en-v1.5")
    with mock.patch("stoa.providers.llm.litellm.embedding") as emb:
        out = llm.embed("hello")
    assert out == [0.5] * 384
    assert emb.call_count == 0                    # never touched litellm for a local embed
    assert llm.embedding_model_id == "local/bge-small-en-v1.5"


def test_local_embed_is_free_and_skips_the_spend_gate(monkeypatch):
    """Local embeds run on the user's CPU → $0 → they legitimately skip the pre-call spend gate and
    the usage meter (mirrors how the local/fake rerankers are ungated). A capped deployment must not
    charge for a free local embed."""
    from stoa.api.spend import SpendExceeded, set_spend_gate
    from stoa.eval.usage import set_usage_sink
    from stoa.providers import local_embedder as le

    class _Stub:
        def __init__(self, model_id):
            self.model_id = model_id
        def embed(self, text):
            return [0.1] * 384

    monkeypatch.setattr(le, "get_local_embedder", lambda mid: _Stub(mid))
    records = []
    set_spend_gate(lambda ctx: (_ for _ in ()).throw(SpendExceeded("gate must not fire for a free local embed")))
    set_usage_sink(records.append)
    try:
        llm = LiteLLMProvider(_cfg()).for_embedder("local/bge-small-en-v1.5")
        out = llm.embed("hello")     # must NOT raise SpendExceeded
    finally:
        set_spend_gate(None)
        set_usage_sink(None)
    assert out == [0.1] * 384
    assert records == []             # emitted no billable usage record


def test_nonlocal_embed_still_checks_spend_and_meters(monkeypatch):
    """Regression: a NON-local embed keeps today's _check_spend + _emit_usage ordering unchanged."""
    from stoa.api.spend import SpendExceeded, set_spend_gate

    set_spend_gate(lambda ctx: (_ for _ in ()).throw(SpendExceeded("cap")))
    try:
        llm = LiteLLMProvider(_cfg())   # default EMBED = bedrock titan (non-local)
        with mock.patch("stoa.providers.llm.litellm.embedding",
                        return_value={"data": [{"embedding": [0.1]}]}):
            with pytest.raises(SpendExceeded):
                llm.embed("x")          # gate fires BEFORE litellm, exactly as before
    finally:
        set_spend_gate(None)
