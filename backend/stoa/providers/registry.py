"""Name-keyed provider registry.

The engine's provider factories (get_llm / get_storage / get_converter / get_reranker) used to
hardcode a string dispatch (`if settings.storage_provider == "s3": ...`). This turns that into a
name -> factory map that a plugin or optional deployment layer can EXTEND via register_*()
WITHOUT editing the engine. The built-in providers register themselves here; build_*() looks the
selected name up and raises a LOUD, actionable error when it isn't registered.

Why the loud error matters: config.py loosened `llm_provider` / `storage_provider` from a pydantic
`Literal[...]` to a plain `str`, so validation moved OFF the model onto THIS boundary. A typo'd
STOA_LLM_PROVIDER now fails with a message that NAMES the bad value and LISTS what is registered
(actionable — the resiliency rule's "meaningful failure message"), instead of a terse pydantic
ValidationError at Settings() construction. The `fake` short-circuit is kept verbatim so the test
provider and today's zero-config defaults stay byte-identical.

Import-cycle note: this module does NOT import the provider modules at top level (they import THIS
module so their public get_*() can delegate to build_*()). The built-ins are registered lazily on
first build via _ensure_builtins(), whose factories import the concrete classes locally. Once the
guard has run it is a no-op, so registration happens exactly once regardless of import order.
"""
from __future__ import annotations

from collections.abc import Callable

from stoa.config import Settings

# name -> factory(settings) -> provider instance. Reranker is keyed differently (see below).
_LLM: dict[str, Callable[[Settings], object]] = {}
_STORAGE: dict[str, Callable[[Settings], object]] = {}
_CONVERTER: dict[str, Callable[[Settings], object]] = {}
# Reranker factories take (model_id, settings) — it selects a backend by model-id PREFIX, not by a
# settings field, so its factory shape differs from the (settings)->instance shape above.
_RERANKER: dict[str, Callable[[str, Settings], object]] = {}

_builtins_registered = False


def register_llm(name: str, factory: Callable[[Settings], object]) -> None:
    _LLM[name] = factory


def register_storage(name: str, factory: Callable[[Settings], object]) -> None:
    _STORAGE[name] = factory


def register_converter(name: str, factory: Callable[[Settings], object]) -> None:
    _CONVERTER[name] = factory


def register_reranker(name: str, factory: Callable[[str, Settings], object]) -> None:
    _RERANKER[name] = factory


def _ensure_builtins() -> None:
    """Register the built-in providers on first use (idempotent). Local imports keep this module
    free of a top-level cycle with the provider modules that delegate to build_*()."""
    global _builtins_registered
    if _builtins_registered:
        return
    _builtins_registered = True  # set BEFORE registering so a re-entrant call can't double-run

    def _build_litellm(settings: Settings) -> object:
        # Byte-identical to the non-fake branch of the old get_llm: same resolve, same embedder
        # guard, same LiteLLMProvider construction. All four inference providers share it — the
        # per-provider model map comes from resolve_model_config(settings.llm_provider).
        from stoa.providers.errors import ProviderConfigError
        from stoa.providers.llm import LiteLLMProvider
        from stoa.providers.models import Task, resolve_model_config
        config = resolve_model_config(settings)
        if not config.model_for(Task.EMBED):
            raise ProviderConfigError(
                f"Provider '{settings.llm_provider}' has no embedding model and none is configured. "
                "Anthropic has no embeddings API — enable the bundled local embedder "
                "(pip install 'stoa[embedder-local]'), or set an embedder another way (run Ollama and "
                "set STOA_MODEL_EMBED=ollama/bge-m3, add an OpenAI/Voyage key, or configure Bedrock).")
        return LiteLLMProvider(config)

    for _name in ("bedrock", "openai", "anthropic", "ollama", "google"):
        register_llm(_name, _build_litellm)

    def _build_s3(settings: Settings) -> object:
        from stoa.providers.storage import S3Storage
        return S3Storage(bucket=settings.s3_bucket, region=settings.aws_region or None)

    def _build_fs(settings: Settings) -> object:
        from stoa.providers.storage import FilesystemStorage
        return FilesystemStorage(root=settings.storage_fs_root)

    register_storage("s3", _build_s3)
    register_storage("filesystem", _build_fs)

    def _build_markitdown(settings: Settings) -> object:
        from stoa.providers.document import MarkItDownConverter
        return MarkItDownConverter()

    register_converter("markitdown", _build_markitdown)

    def _build_local_reranker(model_id: str, settings: Settings) -> object:
        from stoa.providers.reranker import LocalReranker
        return LocalReranker(model_id)

    def _build_hosted_reranker(model_id: str, settings: Settings) -> object:
        from stoa.providers.reranker import HostedReranker
        return HostedReranker(model_id, settings)

    register_reranker("local", _build_local_reranker)
    register_reranker("hosted", _build_hosted_reranker)


def build_llm(settings: Settings) -> object:
    if settings.llm_provider == "fake":
        from stoa.providers.llm import FakeLLM
        return FakeLLM(responses=[])
    _ensure_builtins()
    factory = _LLM.get(settings.llm_provider)
    if factory is None:
        raise ValueError(
            f"Unknown llm_provider '{settings.llm_provider}'. Registered: {sorted(_LLM)}. "
            "Set a valid STOA_LLM_PROVIDER or register it.")
    return factory(settings)


def build_storage(settings: Settings) -> object:
    _ensure_builtins()
    factory = _STORAGE.get(settings.storage_provider)
    if factory is None:
        raise ValueError(
            f"Unknown storage_provider '{settings.storage_provider}'. Registered: {sorted(_STORAGE)}. "
            "Set a valid STOA_STORAGE_PROVIDER or register it.")
    return factory(settings)


def build_converter(settings: Settings) -> object:
    _ensure_builtins()
    name = settings.document_converter
    factory = _CONVERTER.get(name)
    if factory is None:
        raise ValueError(
            f"Unknown document_converter '{name}'. Registered: {sorted(_CONVERTER)}. "
            "Set a valid STOA_DOCUMENT_CONVERTER or register it.")
    return factory(settings)


def build_reranker(model_id: str | None, settings: Settings) -> object | None:
    """Resolve a reranker model id to a backend, byte-identical to the old get_reranker dispatch:
      "" / None              -> None (off)
      fake LLM provider      -> FakeReranker (test determinism, regardless of id)
      "local/…" | "local"    -> the "local" backend (FlashRank)
      any other prefix       -> the "hosted" backend (litellm.rerank validates the id; fail-open)."""
    _ensure_builtins()
    if not model_id:
        return None
    if settings.llm_provider == "fake":
        from stoa.providers.reranker import FakeReranker
        return FakeReranker()
    name = "local" if (model_id.startswith("local/") or model_id == "local") else "hosted"
    return _RERANKER[name](model_id, settings)
