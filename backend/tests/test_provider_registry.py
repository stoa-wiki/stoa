"""Provider REGISTRY seam. The hardcoded string-dispatch in get_llm/get_storage/
get_converter/get_reranker becomes a name-keyed registry a downstream layer can extend without editing the
engine. Every default keeps today's behavior byte-identical; these tests pin that + the loud,
actionable error a bad provider name now raises (validation moved off the config Literal into
build_*). The provider-coupled suites (test_config_providers/test_provider_models/test_storage_s3)
are the byte-identical regression guard alongside these."""
from __future__ import annotations

import pytest

from stoa.config import Settings
from stoa.providers import registry


def test_build_llm_fake_short_circuit_returns_fakellm():
    from stoa.providers.llm import FakeLLM
    llm = registry.build_llm(Settings(_env_file=None, llm_provider="fake"))
    assert isinstance(llm, FakeLLM)


def test_build_llm_builtin_providers_resolve_litellm():
    from stoa.providers.llm import LiteLLMProvider
    # bedrock resolves an embedder (Titan) with no region needed -> LiteLLMProvider, as get_llm did.
    llm = registry.build_llm(Settings(_env_file=None, llm_provider="bedrock"))
    assert isinstance(llm, LiteLLMProvider)


def test_build_llm_unknown_provider_raises_loud_error_naming_it():
    with pytest.raises(ValueError, match="bogusprovider") as exc:
        registry.build_llm(Settings(_env_file=None, llm_provider="bogusprovider"))
    # The error must be actionable: name the bad value AND list what IS registered.
    assert "STOA_LLM_PROVIDER" in str(exc.value)
    assert "bedrock" in str(exc.value)


def test_get_llm_delegates_to_build_llm():
    # The public factory now delegates to the registry -- behavior identical.
    from stoa.providers.llm import FakeLLM, get_llm
    assert isinstance(get_llm(Settings(_env_file=None, llm_provider="fake")), FakeLLM)


def test_register_and_build_custom_llm():
    sentinel = object()
    registry.register_llm("overlay-test-llm", lambda settings: sentinel)
    try:
        got = registry.build_llm(Settings(_env_file=None, llm_provider="overlay-test-llm"))
        assert got is sentinel
    finally:
        registry._LLM.pop("overlay-test-llm", None)


def test_build_storage_dispatch_and_default():
    from stoa.providers.storage import FilesystemStorage, S3Storage
    s3 = registry.build_storage(Settings(_env_file=None, storage_provider="s3",
                                         s3_bucket="b", aws_region="us-west-2"))
    assert isinstance(s3, S3Storage)
    fs = registry.build_storage(Settings(_env_file=None))  # defaults to filesystem
    assert isinstance(fs, FilesystemStorage)


def test_build_storage_unknown_raises_loud_error():
    with pytest.raises(ValueError, match="weirdstore") as exc:
        registry.build_storage(Settings(_env_file=None, storage_provider="weirdstore"))
    assert "STOA_STORAGE_PROVIDER" in str(exc.value)


def test_get_storage_delegates_to_build_storage():
    from stoa.providers.storage import FilesystemStorage, get_storage
    assert isinstance(get_storage(Settings(_env_file=None)), FilesystemStorage)


def test_build_converter_default_is_markitdown():
    from stoa.providers.document import MarkItDownConverter
    conv = registry.build_converter(Settings(_env_file=None))
    assert isinstance(conv, MarkItDownConverter)


def test_build_converter_unknown_raises_loud_error():
    with pytest.raises(ValueError, match="fancyconv") as exc:
        registry.build_converter(Settings(_env_file=None, document_converter="fancyconv"))
    assert "STOA_DOCUMENT_CONVERTER" in str(exc.value)


def test_get_converter_delegates_to_build_converter():
    from stoa.providers.document import MarkItDownConverter, get_converter
    assert isinstance(get_converter(Settings(_env_file=None)), MarkItDownConverter)


def test_build_reranker_matches_get_reranker_dispatch():
    from stoa.providers.reranker import FakeReranker, HostedReranker, LocalReranker
    fake_s = Settings(_env_file=None, llm_provider="fake")
    real_s = Settings(_env_file=None, llm_provider="bedrock")
    assert registry.build_reranker("", real_s) is None                 # off
    assert isinstance(registry.build_reranker("anything", fake_s), FakeReranker)
    assert isinstance(registry.build_reranker("local/ms-marco", real_s), LocalReranker)
    assert isinstance(registry.build_reranker("local", real_s), LocalReranker)
    assert isinstance(registry.build_reranker("bedrock/rerank", real_s), HostedReranker)
    # Unknown prefix falls through to hosted (litellm validates) -- byte-identical to get_reranker.
    assert isinstance(registry.build_reranker("mystery/x", real_s), HostedReranker)


def test_get_reranker_delegates_to_build_reranker():
    from stoa.providers.reranker import LocalReranker, get_reranker
    r = get_reranker("local/ms-marco", Settings(_env_file=None, llm_provider="bedrock"))
    assert isinstance(r, LocalReranker)
