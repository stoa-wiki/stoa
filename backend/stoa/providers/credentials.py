"""Per-request, per-(tenant, provider) credential resolution.

Why this seam exists — the bring-your-own-key story in plain terms
------------------------------------------------------------------
On the single-user engine, the model credentials come from the process ENVIRONMENT
(STOA_OPENAI_API_KEY, the Bedrock task role, …) and every request uses the same ones. A multi-tenant
deployment is different: each TENANT (a customer account) can bring their OWN keys, and
crucially can bring SEVERAL AT ONCE — an OpenAI key AND an Anthropic key — so their brains can use
whichever provider a given model needs. Those keys are per-tenant secrets the deployment layer
stores; the engine must NOT know where they live.

This module is that hook. `resolve_model_config_for` starts from the engine's env-derived
`ModelConfig` (the SAME object today's code builds) and, WHEN a tenant_id is supplied, overlays the
tenant's keys for EVERY provider slot at once (multi-key). The default resolver returns None for
every provider, so with no tenant_id the result is byte-identical to `resolve_model_config` — the
single-user / self-host path is completely unchanged.

The `require=` guard is the anti-footgun: if the caller says "this request needs an OpenAI key" and
the tenant has none, we RAISE a loud, actionable error naming the provider and the tenant. We must
NEVER silently fall back to the env key or to another tenant's key — that is exactly the
cross-tenant credential leak a multi-tenant system has to prevent. Fail loud, fail closed.

Wiring note: this is the pure resolver + its default. The HTTP `/api` path
(deps.get_llm_dep) and the MCP per-call path (llm_resolver) are where an installed deployment layer
eventually calls this with a real per-tenant resolver; the engine ships only the byte-identical
default so nothing changes for single-user until a resolver is injected.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from stoa.config import Settings
from stoa.providers.models import ModelConfig, resolve_model_config

# The provider slots a tenant can bring a key for. Bedrock's "key" is the optional bearer token
# (bedrock_api_key); most Bedrock deployments authenticate via the AWS credential chain instead.
_KEYED_PROVIDERS = ("openai", "anthropic", "bedrock", "google")

# A resolver maps (tenant_id, provider) -> the tenant's API key for that provider, or None if they
# have none. The default resolver has NO per-tenant store, so it always returns None -> the
# env-derived base is used unchanged (byte-identical single-user behavior).
Resolver = Callable[[str, str], str | None]


def _env_resolver(tenant_id: str, provider: str) -> str | None:
    """Default: no per-tenant keys — every provider resolves to None, so the env base wins."""
    return None


def resolve_model_config_for(
    settings: Settings,
    *,
    tenant_id: str | None = None,
    resolver: Resolver = _env_resolver,
    require: str | None = None,
) -> ModelConfig:
    """Resolve the effective ModelConfig for a request, overlaying a tenant's BYO keys when present.

    Args:
        settings: the engine settings (the env-derived base ModelConfig is built from these).
        tenant_id: the tenant whose keys to overlay. None (default) => env base only, byte-identical
            to resolve_model_config; the resolver is NOT consulted at all.
        resolver: (tenant_id, provider) -> key-or-None. Consulted once per keyed provider so a
            tenant's OpenAI + Anthropic + Bedrock keys ALL land at once (multi-key). A None from the
            resolver falls back to that slot's env value (no wipe).
        require: if given, the provider this request MUST have a usable key for; raises a loud,
            actionable ValueError when absent — NEVER a silent fallback to env/another tenant.
            CAUTION: require="bedrock" only makes sense for BEARER-TOKEN Bedrock — most Bedrock
            deploys authenticate via the AWS credential chain (an IAM role), NOT bedrock_api_key,
            so requiring "bedrock" would false-negative for an IAM-auth tenant. Only pass it when
            the caller genuinely gates on a per-tenant Bedrock bearer token.

    Returns the resolved ModelConfig (a copy; the base is never mutated)."""
    # Validate the required-provider name up front so an unknown value fails loudly with a clear
    # message instead of a confusing getattr->None (and before we index `keys` below).
    if require is not None and require not in _KEYED_PROVIDERS:
        raise ValueError(
            f"Unknown required provider '{require}'. Known keyed providers: "
            f"{', '.join(_KEYED_PROVIDERS)}.")

    cfg = resolve_model_config(settings)  # env base — all provider slots populated from Settings
    if tenant_id is not None:
        keys = {p: resolver(tenant_id, p) for p in _KEYED_PROVIDERS}
        # The `require` guard checks what the TENANT actually resolved (keys[require]) — NOT the
        # post-fallback cfg. If we checked cfg after the env overlay below, a tenant with no key
        # would silently pass on the shared env key: a cross-tenant credential leak. Fail closed.
        if require and not keys[require]:
            raise ValueError(
                f"Tenant {tenant_id} has no '{require}' API key configured. Add a key for that "
                "provider or choose a provider you have a key for.")
        cfg = replace(
            cfg,
            openai_api_key=keys["openai"] or cfg.openai_api_key,
            anthropic_api_key=keys["anthropic"] or cfg.anthropic_api_key,
            bedrock_api_key=keys["bedrock"] or cfg.bedrock_api_key,
            google_api_key=keys["google"] or cfg.google_api_key,
        )
    elif require and not getattr(cfg, f"{require}_api_key", None):
        # Single-user / self-host: no tenant, so the env key is the operator's OWN (no leak
        # concern) — but still fail loud if the required provider has no key configured at all.
        raise ValueError(
            f"No '{require}' API key configured. Set STOA_{require.upper()}_API_KEY (or that "
            "provider's credentials) or choose a provider you have a key for.")
    return cfg
