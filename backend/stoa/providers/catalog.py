"""Offline model catalog: per-provider option lists for the Settings dropdowns, built from the
curated DEFAULTS table + LiteLLM's bundled metadata (context window, cost, embedding dim,
capability flags). Pure — no network, no provider calls. The Settings UI fills its dropdowns from
this; live validation of a chosen model is a separate concern (providers.validate)."""
from __future__ import annotations

from stoa.providers.models import DEFAULTS, Task, embedder_dim

# A small curated set of well-known alternatives beyond the single DEFAULT, per provider+role.
# Keeps the dropdown useful without a live list. (Verified ids; extend freely.)
_CURATED: dict[str, dict[str, list[str]]] = {
    "bedrock": {
        "chat": ["bedrock/us.anthropic.claude-opus-4-8", "bedrock/us.anthropic.claude-sonnet-4-6"],
        "embed": ["bedrock/amazon.titan-embed-text-v2:0", "bedrock/amazon.titan-embed-text-v1"],
    },
    "openai": {
        # The gpt-5.6 reasoning family (sol/terra/luna) is offered. OpenAI REJECTS function
        # tools on /v1/chat/completions for that family ("Function tools with reasoning_effort are not
        # supported … use /v1/responses"), which used to break stoa's forced-tool EXTRACT/DESCRIBE — so
        # they were excluded. Per-model request-shaping (structured_output_mode
        # → strict response_format json_schema for OpenAI) removed the forced tool, so plain json_schema
        # works on 5.6. gpt-5.6-sol is now the OpenAI EXTRACT/RECONCILE/CHAT default (2026-08-11) — the
        # promotion was a live-works verification (a real 5.6-sol structured extract passed), NOT a
        # full quality/cost A/B evaluation (that A/B stays available as a follow-up — see
        # test_eval_structured_shape.py). Default leads the list; gpt-5.5 stays selectable right after it.
        "chat": ["openai/gpt-5.6-sol", "openai/gpt-5.5", "openai/gpt-5.6-terra", "openai/gpt-5.6-luna",
                 "openai/gpt-5", "openai/gpt-5.4-mini", "openai/gpt-5.4-nano"],
        "embed": ["openai/text-embedding-3-small", "openai/text-embedding-3-large"],
    },
    "anthropic": {
        "chat": ["anthropic/claude-opus-4-8", "anthropic/claude-sonnet-5", "anthropic/claude-haiku-4-5"],
        # Anthropic ships no embeddings API, but the dropdown must NOT be blank — offer the
        # cloud opt-ins so a user can bring a second key: Voyage (Anthropic's OWN official
        # recommendation) + OpenAI 3-small (ubiquitous). The bundled LOCAL embedder is added
        # separately, provider-wide, only when fastembed is importable (mirrors the local reranker).
        "embed": ["voyage/voyage-3.5", "openai/text-embedding-3-small"],
    },
    "ollama": {
        # No curated suggestions: Ollama models are per-install and unverifiable offline. The live
        # GET /api/tags probe (providers.validate) + the free-text custom-model-id field are the
        # honest source. Keeps the dropdown from offering models a given server may not have pulled.
        "chat": [],
        "embed": [],
    },
}

# Curated hosted reranker model ids per provider (cross-encoders — a separate pool from chat/embed).
# Bedrock rerank is GA in us-west-2 (amazon.rerank-v1:0, cohere.rerank-v3-5:0); voyage/jina are
# reachable via litellm.rerank. The local FlashRank option is added separately (only when the
# optional dep is importable). Extend freely.
_RERANK_CURATED: dict[str, list[str]] = {
    "bedrock": ["bedrock/cohere.rerank-v3-5:0", "bedrock/amazon.rerank-v1:0"],
    "openai": [],       # no rerank API
    "anthropic": [],    # no rerank API
    "ollama": [],       # no rerank API
}
_LOCAL_RERANK_ID = "local/ms-marco-MiniLM-L-12-v2"

# The bundled local embedder option: fastembed ONNX bge-small (384-dim, MIT). Offered
# provider-wide — a universal zero-setup, $0, offline embed floor — but ONLY when the optional
# `fastembed` extra is importable, exactly like the local reranker option below.
_LOCAL_EMBED_ID = "local/bge-small-en-v1.5"


def _local_reranker_available() -> bool:
    """True when the optional flashrank dep is importable (so we never offer a broken local option)."""
    import importlib.util
    return importlib.util.find_spec("flashrank") is not None


def _local_embedder_available() -> bool:
    """True when the optional fastembed dep is importable (so we never offer a broken local embed
    option). Mirrors _local_reranker_available."""
    import importlib.util
    return importlib.util.find_spec("fastembed") is not None


def reranker_catalog(providers: list[str], *, local_available: bool | None = None) -> list[dict]:
    """Option list for the `reranker` stage: a None/off option (always), the bundled local option
    (only when flashrank is importable), then hosted reranker ids per configured provider. Pure
    offline; each option carries id/label/provider like the other catalog options."""
    if local_available is None:
        local_available = _local_reranker_available()
    opts: list[dict] = [{"id": "", "label": "None (off)", "is_default": True, "provider": ""}]
    if local_available:
        opts.append({"id": _LOCAL_RERANK_ID, "label": "ms-marco-MiniLM-L-12-v2 (local)",
                     "is_default": False, "provider": "local"})
    for prov in providers:
        for mid in _RERANK_CURATED.get(prov, []):
            opts.append({"id": mid, "label": mid.split("/", 1)[-1], "is_default": False,
                         "provider": prov})
    return opts


_INFERENCE_TASKS = (Task.DESCRIBE, Task.EXTRACT, Task.RECONCILE, Task.CHAT)


def _meta(model_id: str) -> dict:
    """Best-effort offline metadata for a model id. Never raises."""
    out: dict = {}
    try:
        import litellm
        info = litellm.get_model_info(model_id) or {}
        if info.get("max_input_tokens"):
            out["context_window"] = info["max_input_tokens"]
        if info.get("input_cost_per_token"):
            out["input_cost_per_token"] = info["input_cost_per_token"]
        if info.get("supports_function_calling") is not None:
            out["supports_tools"] = bool(info["supports_function_calling"])
    except Exception:  # noqa: BLE001 — metadata is best-effort
        pass
    return out


def _option(model_id: str, *, is_default: bool, embed: bool) -> dict:
    opt = {"id": model_id, "label": model_id.split("/", 1)[-1], "is_default": is_default}
    opt.update(_meta(model_id))
    if embed:
        dim = embedder_dim(model_id)
        if dim:
            opt["dim"] = dim
    return opt


def provider_catalog(provider: str, *, local_embed_available: bool | None = None) -> dict:
    """{'describe': [opt...], 'extract': [...], 'reconcile': [...], 'chat': [...], 'embed': [...]}
    for a provider, or {} if unknown. Inference tasks share the curated 'chat' list (same model
    pool); each task marks ITS DEFAULTS entry as is_default. 'embed' uses the curated embed list,
    plus the bundled LOCAL embedder option when fastembed is importable (mirrors how the local
    reranker is offered only when its dep is present)."""
    if provider not in DEFAULTS:
        return {}
    if local_embed_available is None:
        local_embed_available = _local_embedder_available()
    curated = _CURATED.get(provider, {"chat": [], "embed": []})
    seed_default = provider != "ollama"  # ollama: no offline-guessable ids at all
    out: dict = {}
    for task in _INFERENCE_TASKS:
        default_id = DEFAULTS[provider].get(task)
        seed = [default_id] if (default_id and seed_default) else []
        ids = list(dict.fromkeys([*seed, *curated.get("chat", [])]))
        out[task.value] = [_option(mid, is_default=(mid == default_id), embed=False) for mid in ids]
    embed_default = DEFAULTS[provider].get(Task.EMBED)
    embed_seed = [embed_default] if (embed_default and seed_default) else []
    embed_ids = list(dict.fromkeys([*embed_seed, *curated.get("embed", [])]))
    embed_opts = [_option(mid, is_default=(mid == embed_default), embed=True) for mid in embed_ids]
    if local_embed_available:
        # The bundled local embedder — a universal zero-setup embed floor offered for every provider.
        # It's never a provider DEFAULT here (the DEFAULTS table + resolver decide the auto-selection);
        # this just makes it a discoverable, one-click choice in the dropdown.
        embed_opts.append(_option(_LOCAL_EMBED_ID, is_default=False, embed=True))
    out["embed"] = embed_opts
    return out


_STAGE_KEYS = ("describe", "extract", "reconcile", "chat", "embed", "reranker")


def union_catalog(providers: list[str], *, local_embed_available: bool | None = None) -> dict:
    """Per-stage option lists merged across several providers, each option tagged with its
    `provider`. Unknown providers contribute nothing. Order follows the `providers` list (so the UI
    groups them in that order). Pure offline — delegates to provider_catalog per provider.

    The bundled LOCAL embedder is a single shared backend, so it's appended ONCE to the embed
    stage tagged `provider="local"` (not duplicated per provider) — exactly how the local reranker is
    handled in reranker_catalog."""
    if local_embed_available is None:
        local_embed_available = _local_embedder_available()
    out: dict = {k: [] for k in _STAGE_KEYS}
    for prov in providers:
        # Per-provider catalogs WITHOUT the local embed option (added once below), so it isn't
        # duplicated once per configured provider.
        cat = provider_catalog(prov, local_embed_available=False)  # {} for unknown
        for stage, opts in cat.items():
            for opt in opts:
                out[stage].append({**opt, "provider": prov})
    if local_embed_available:
        out["embed"].append({**_option(_LOCAL_EMBED_ID, is_default=False, embed=True),
                             "provider": "local"})
    out["reranker"] = reranker_catalog(providers)
    return out
