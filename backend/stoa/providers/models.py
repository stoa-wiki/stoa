"""Per-task model selection: the Task enum, opinionated per-provider defaults, and the
resolver that turns Settings into a ModelConfig (the resolved per-task model map + the
provider credentials needed to call them). Pure config logic — no network, no LLM calls.

Model strings are litellm `provider/model` ids. Defaults verified 2026-06-25 (Claude ids
from the claude-api skill; OpenAI/local from live research). These are the zero-config seed,
not a maintained source of truth — a later iteration adds live discovery + metadata on top.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from stoa.config import Settings
from stoa.providers.egress_lock import allowed_prefixes as _egress_allowed_prefixes


class Task(str, Enum):
    EMBED = "embed"
    DESCRIBE = "describe"      # fast/cheap one-liner
    CONTEXTUALIZE = "contextualize"  # cheap/fast: per-chunk situating blurb (Contextual Retrieval)
    EXTRACT = "extract"        # strong reasoner, structured JSON
    RECONCILE = "reconcile"    # strong reasoner
    CHAT = "chat"              # strong reasoner


# provider -> task -> litellm provider/model string (None = provider can't do that task).
DEFAULTS: dict[str, dict[Task, str | None]] = {
    "bedrock": {
        Task.EMBED: "bedrock/amazon.titan-embed-text-v2:0",
        # Bedrock profile IDs are inconsistent: opus-4-8 is bare, but haiku-4-5 only exists
        # as the dated inference-profile id (verified against `aws bedrock
        # list-inference-profiles` us-west-2 — the bare form is rejected as invalid).
        Task.DESCRIBE: "bedrock/us.anthropic.claude-haiku-4-5-20251001-v1:0",
        Task.CONTEXTUALIZE: "bedrock/us.anthropic.claude-haiku-4-5-20251001-v1:0",
        Task.EXTRACT: "bedrock/us.anthropic.claude-opus-4-8",
        Task.RECONCILE: "bedrock/us.anthropic.claude-opus-4-8",
        Task.CHAT: "bedrock/us.anthropic.claude-opus-4-8",
    },
    "openai": {
        Task.EMBED: "openai/text-embedding-3-small",
        # DESCRIBE/CONTEXTUALIZE stay on the deliberately cheap ingest tier (gpt-5.4-mini) —
        # bumping the high-volume per-chunk stages to 5.6 would needlessly raise ingest cost.
        Task.DESCRIBE: "openai/gpt-5.4-mini",
        Task.CONTEXTUALIZE: "openai/gpt-5.4-mini",
        # Strong-reasoner tier promoted gpt-5.5 → gpt-5.6-sol (2026-08-11): live-works-verified (a real
        # gpt-5.6-sol structured EXTRACT via strict json_schema passed once request-shaping unlocked
        # the family). gpt-5.5 remains a selectable option in the catalog; the quality/cost A/B evaluation
        # was NOT run and stays available as an optional follow-up (see test_eval_structured_shape.py).
        Task.EXTRACT: "openai/gpt-5.6-sol",
        Task.RECONCILE: "openai/gpt-5.6-sol",
        Task.CHAT: "openai/gpt-5.6-sol",
    },
    "anthropic": {
        Task.EMBED: None,  # Anthropic has no embeddings API — see resolver fallback
        Task.DESCRIBE: "anthropic/claude-haiku-4-5",
        Task.CONTEXTUALIZE: "anthropic/claude-haiku-4-5",
        Task.EXTRACT: "anthropic/claude-opus-4-8",
        Task.RECONCILE: "anthropic/claude-opus-4-8",
        Task.CHAT: "anthropic/claude-opus-4-8",
    },
    "google": {
        # Rolling `-latest` aliases on purpose: Gemini model ids churn fast (e.g. `gemini-2.5-flash`
        # is already retired for new keys) and Google hot-swaps the `-latest` alias to the current
        # model with ~2-week notice — pinning `-latest` tracks the live model instead of breaking on a
        # silent id retirement. Unlike Anthropic, Google HAS an embeddings API, so EMBED is a REAL
        # model (gemini-embedding-001) and NO embedder-fallback path applies.
        Task.EMBED: "gemini/gemini-embedding-001",
        Task.DESCRIBE: "gemini/gemini-flash-lite-latest",
        Task.CONTEXTUALIZE: "gemini/gemini-flash-lite-latest",
        Task.EXTRACT: "gemini/gemini-pro-latest",
        Task.RECONCILE: "gemini/gemini-pro-latest",
        Task.CHAT: "gemini/gemini-pro-latest",
    },
    "ollama": {
        Task.EMBED: "ollama/bge-m3",
        Task.DESCRIBE: "ollama_chat/qwen3:8b",
        Task.CONTEXTUALIZE: "ollama_chat/qwen3:8b",
        Task.EXTRACT: "ollama_chat/qwen3:32b",
        Task.RECONCILE: "ollama_chat/qwen3:32b",
        Task.CHAT: "ollama_chat/qwen3:32b",
    },
}

# The embedder fallback used when an inference provider has no embeddings API (Anthropic),
# available only when a Bedrock region is configured. Sourced from the table — single point of truth.
_BEDROCK_TITAN = DEFAULTS["bedrock"][Task.EMBED]

# The bundled LOCAL (fastembed ONNX, free, offline, no-torch) embedder fallback. Used when the
# selected inference provider has no embeddings API (Anthropic) AND no Bedrock region is configured
# AND the optional `fastembed` extra is importable — so an Anthropic-only newcomer (no AWS, no Ollama)
# gets a working embedder on their own CPU instead of the no-embedder onboarding cliff. Dispatched by
# the `local/` prefix in LiteLLMProvider.embed(). Its dimension is unknown to litellm metadata (384,
# stamped lazily on first embed).
_LOCAL_EMBED_FALLBACK = "local/bge-small-en-v1.5"


def _fastembed_available() -> bool:
    """True when the optional `fastembed` dep is importable — so the local-embedder fallback is only
    ever auto-selected when it can actually run (a lean install without the extra keeps the "" sentinel
    + today's actionable error). Mirrors catalog._local_reranker_available."""
    import importlib.util
    return importlib.util.find_spec("fastembed") is not None


def embedder_dim(model_id: str) -> int | None:
    """The embedding output dimension for a litellm model id, from litellm's offline metadata.
    Returns None when unknown (e.g. local Ollama embedders aren't catalogued) — callers stamp the
    dimension lazily from the first real embedding instead. Never raises, never hits the network."""
    try:
        import litellm
        info = litellm.get_model_info(model_id)
        size = (info or {}).get("output_vector_size")
        return int(size) if size else None
    except Exception:  # noqa: BLE001 — metadata is best-effort; absence is normal
        return None


def provider_of(model_id: str) -> str:
    """Derive the provider key from a litellm model id by its prefix. Mirrors the auth dispatch in
    LiteLLMProvider._params_for (bedrock/openai/anthropic/ollama). `ollama_chat/` maps to `ollama`;
    a bare id (no '/') is openai, litellm's default. Empty in → empty out (unset stage)."""
    if not model_id:
        return ""
    prefix = model_id.split("/", 1)[0] if "/" in model_id else "openai"
    return "ollama" if prefix == "ollama_chat" else prefix


@dataclass
class ModelConfig:
    """Resolved per-task models + the credentials litellm needs. Built by resolve_model_config."""
    models: dict[Task, str]
    aws_region: str | None = None
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    google_api_key: str | None = None
    ollama_base_url: str | None = None
    bedrock_api_key: str | None = None
    # Optional endpoint override applied to NON-Ollama providers (bedrock/openai/anthropic/…) as
    # litellm's `api_base`. None (the default) → no override, so the single-user engine is
    # byte-identical (Ollama has its OWN base-url logic via `ollama_base_url` and is untouched by this).
    # The managed edition can set this to its hosted private-inference endpoint so a no-key tenant's
    # calls route there; the open-source engine leaves it None.
    api_base: str | None = None
    # Force the structured-output request shape ("json_schema" | "function"), overriding the
    # per-model gate. None = let structured_output_mode decide per model. The eval-A/B lever +
    # operator escape hatch (from STOA_MODEL_STRUCTURED_MODE); normally None so the gate governs.
    structured_mode_override: str | None = None
    # Fail-closed egress-lock: the boundary allowlist (litellm provider prefixes) this config is
    # permitted to dispatch to. Empty tuple (the default) = feature OFF → dispatch is byte-identical.
    # Resolved from STOA_MODEL_ALLOWED_PREFIXES in resolve_model_config; enforced at the dispatch
    # boundary in LiteLLMProvider (providers/egress_lock.py). replace()/copy.copy preserve it across
    # for_task / for_embedder / with_task_overrides, so a merged per-brain override is still enforced.
    allowed_prefixes: tuple[str, ...] = ()
    # Fail-closed no-env-key guard (default-off). False (the default) → byte-identical: LiteLLMProvider
    # attaches an explicit api_key only when configured and otherwise lets litellm fall back to the ambient
    # provider env var (OPENAI_API_KEY/…) — convenient + safe for a self-hoster (their env key is their
    # own). A multi-tenant overlay builds a KEY-STRIPPED per-tenant config and sets this True so a slot the
    # tenant lacks CANNOT silently dispatch on the operator's env key (it fails closed pre-dispatch instead).
    # replace()/copy.copy preserve it across for_task / for_embedder / with_task_overrides.
    no_env_key_fallback: bool = False

    def model_for(self, task: Task) -> str:
        return self.models[task]


def _env_override(settings: Settings, task: Task) -> str | None:
    return getattr(settings, f"model_{task.value}", None) or None


def _legacy_bedrock_model(settings: Settings, task: Task) -> str | None:
    """For the `bedrock` provider only, honor the legacy single-model deploy knobs so a customized
    STOA_BEDROCK_MODEL_ID / STOA_BEDROCK_EMBEDDING_MODEL_ID isn't silently dropped. The strong
    inference tier (EXTRACT/RECONCILE/CHAT) maps to bedrock_model_id; EMBED to the embedding id.
    DESCRIBE deliberately falls through to the per-task fast-tier default (the legacy single
    inference model does NOT override the fast tier). Stock defaults resolve identically to DEFAULTS.
    """
    if settings.llm_provider != "bedrock":
        return None
    if task in (Task.EXTRACT, Task.RECONCILE, Task.CHAT) and settings.bedrock_model_id:
        return f"bedrock/{settings.bedrock_model_id}"
    if task is Task.EMBED and settings.bedrock_embedding_model_id:
        return f"bedrock/{settings.bedrock_embedding_model_id}"
    return None


def resolve_model_config(settings: Settings) -> ModelConfig:
    """Resolve the effective per-task model map from Settings: per-task env override wins, then the
    legacy bedrock deploy knobs (bedrock provider only), else the selected provider's default; the
    Anthropic embedder falls back to Bedrock Titan when a region is configured (a usable default —
    a later iteration makes the no-embedder case an explicit prompt)."""
    provider = settings.llm_provider
    base = DEFAULTS.get(provider, DEFAULTS["bedrock"])
    models: dict[Task, str] = {}
    for task in Task:
        override = _env_override(settings, task)
        if override:
            models[task] = override
            continue
        legacy = _legacy_bedrock_model(settings, task)
        if legacy:
            models[task] = legacy
            continue
        default = base.get(task)
        if default is None and task is Task.EMBED:
            # provider can't embed (Anthropic). Fallback priority:
            #  1. Bedrock Titan when a region is set — an explicit Bedrock-reachable signal (the engine
            #     dropped the stoa region default, so this fires only when the operator actually
            #     configured STOA_AWS_REGION); don't silently downgrade a user who set up AWS.
            #  2. else the bundled LOCAL fastembed embedder when the optional extra is importable — a
            #     $0, offline, on-par-with-OpenAI-3-small default on the user's own CPU (turns the
            #     no-embedder onboarding cliff into "just works").
            #  3. else the "" sentinel + today's actionable error (a lean install without the extra
            #     still fails loudly with guidance to install it / configure a provider).
            if settings.aws_region:
                default = _BEDROCK_TITAN
            elif _fastembed_available():
                default = _LOCAL_EMBED_FALLBACK
            else:
                default = None
        models[task] = default or ""  # "" sentinel; get_llm guards EMBED downstream
    return ModelConfig(
        models=models,
        aws_region=settings.aws_region or None,
        openai_api_key=settings.openai_api_key or None,
        anthropic_api_key=settings.anthropic_api_key or None,
        google_api_key=settings.google_api_key or None,
        ollama_base_url=settings.ollama_base_url or None,
        bedrock_api_key=settings.bedrock_api_key or None,
        structured_mode_override=getattr(settings, "model_structured_mode", None) or None,
        allowed_prefixes=_egress_allowed_prefixes(settings),
    )


def default_embedder(settings: Settings) -> tuple[str, int | None]:
    """The instance-default embedder a new brain inherits + pins: its litellm model string and its
    known dimension (None ⇒ stamp lazily on first embed). The `fake` provider maps to the test
    embedder id; every real provider resolves through the per-task map (honoring STOA_MODEL_EMBED)."""
    if settings.llm_provider == "fake":
        return "fake-embedding", None
    model = resolve_model_config(settings).model_for(Task.EMBED)
    return model, embedder_dim(model)
