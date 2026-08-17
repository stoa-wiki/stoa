"""Per-request, per-(tenant, provider) multi-key credential resolution.

A user can Bring Their Own Keys from several providers AT ONCE (an OpenAI key AND an
Anthropic key). This seam lets an optional deployment layer populate the WHOLE multi-provider ModelConfig
from a per-tenant resolver, WITHOUT the engine knowing where the keys come from. The default
(_env_resolver + no tenant_id) is byte-identical to today's env-derived resolve_model_config, so
single-user / self-host is unchanged. A `require`d provider with no key fails LOUDLY (never a silent
fallback to env or to another tenant's key — that would be a cross-tenant credential leak)."""
from __future__ import annotations

import pytest

from stoa.config import Settings
from stoa.providers.credentials import resolve_model_config_for
from stoa.providers.models import resolve_model_config


def test_default_env_resolver_is_byte_identical_to_resolve_model_config():
    s = Settings(_env_file=None, llm_provider="bedrock", aws_region="us-west-2")
    base = resolve_model_config(s)
    got = resolve_model_config_for(s)  # no tenant_id, default _env_resolver
    assert got == base


def test_no_tenant_id_ignores_resolver_entirely():
    # Without a tenant_id the per-tenant resolver is never consulted (byte-identical env path).
    s = Settings(_env_file=None, llm_provider="openai", openai_api_key="env-key")
    def _boom(tenant_id, provider):
        raise AssertionError("resolver must not be called without a tenant_id")
    got = resolve_model_config_for(s, resolver=_boom)
    assert got.openai_api_key == "env-key"


def test_multi_key_both_openai_and_anthropic_land_in_config():
    # THE multi-key requirement: a tenant brings BOTH an OpenAI and an Anthropic key at once.
    s = Settings(_env_file=None, llm_provider="openai")
    keys = {"openai": "sk-openai-t1", "anthropic": "sk-anthropic-t1", "bedrock": None}
    cfg = resolve_model_config_for(s, tenant_id="t1",
                                   resolver=lambda tid, prov: keys.get(prov))
    assert cfg.openai_api_key == "sk-openai-t1"
    assert cfg.anthropic_api_key == "sk-anthropic-t1"


def test_multi_key_google_lands_in_config():
    # A tenant's Google (Gemini) key overlays like the other keyed providers.
    s = Settings(_env_file=None, llm_provider="google")
    cfg = resolve_model_config_for(s, tenant_id="t1",
                                   resolver=lambda tid, prov: {"google": "gk-t1"}.get(prov))
    assert cfg.google_api_key == "gk-t1"


def test_tenant_key_overrides_env_but_missing_falls_back_to_env():
    s = Settings(_env_file=None, llm_provider="openai",
                 openai_api_key="env-openai", anthropic_api_key="env-anthropic")
    # tenant supplies only openai; anthropic falls back to the env base (no wipe).
    cfg = resolve_model_config_for(s, tenant_id="t2",
                                   resolver=lambda tid, prov: {"openai": "tenant-openai"}.get(prov))
    assert cfg.openai_api_key == "tenant-openai"
    assert cfg.anthropic_api_key == "env-anthropic"


def test_require_provider_with_no_key_raises_loud_error_naming_it():
    s = Settings(_env_file=None, llm_provider="openai")  # no env openai key
    with pytest.raises(ValueError, match="openai") as exc:
        resolve_model_config_for(s, tenant_id="t3",
                                 resolver=lambda tid, prov: None, require="openai")
    assert "t3" in str(exc.value)          # names the tenant
    # NEVER a silent fallback: the message tells the user to add a key / pick a provider they have.
    assert "key" in str(exc.value).lower()


def test_require_satisfied_by_tenant_key_does_not_raise():
    s = Settings(_env_file=None, llm_provider="anthropic")
    cfg = resolve_model_config_for(
        s, tenant_id="t4", require="anthropic",
        resolver=lambda tid, prov: "sk-ant-t4" if prov == "anthropic" else None)
    assert cfg.anthropic_api_key == "sk-ant-t4"


# The multi-tenant-shape guard (the real bug): the require check MUST validate the TENANT's resolved key,
# not the post-env-fallback cfg. When the env base HAS a shared key for the required provider but the
# tenant brought NONE, silently returning the env key is a cross-tenant credential leak — it must
# RAISE. The earlier tests used the no-env-key shape, which masked this.
@pytest.mark.parametrize("provider", ["openai", "anthropic", "bedrock", "google"])
def test_require_raises_even_when_env_key_present(provider):
    s = Settings(_env_file=None, llm_provider=provider, **{f"{provider}_api_key": f"env-{provider}"})
    with pytest.raises(ValueError, match=provider) as exc:
        resolve_model_config_for(s, tenant_id="t-leak",
                                 resolver=lambda tid, prov: None, require=provider)
    assert "t-leak" in str(exc.value)              # names the tenant
    assert "key" in str(exc.value).lower()         # actionable: tells them to add a key


@pytest.mark.parametrize("provider", ["openai", "anthropic", "bedrock", "google"])
def test_require_passes_when_tenant_has_the_key(provider):
    # Env has a shared key too, but the tenant brings its OWN; no raise and the returned cfg carries
    # the TENANT's key (never the shared env one).
    s = Settings(_env_file=None, llm_provider=provider, **{f"{provider}_api_key": f"env-{provider}"})
    cfg = resolve_model_config_for(
        s, tenant_id="t-ok", require=provider,
        resolver=lambda tid, prov: f"tenant-{provider}" if prov == provider else None)
    assert getattr(cfg, f"{provider}_api_key") == f"tenant-{provider}"


def test_require_unknown_provider_raises_clear_error():
    # A require= value that isn't a keyed provider must fail loudly (not a confusing getattr->None).
    s = Settings(_env_file=None, llm_provider="openai", openai_api_key="env-openai")
    with pytest.raises(ValueError, match="cohere"):
        resolve_model_config_for(s, tenant_id="t5",
                                 resolver=lambda tid, prov: None, require="cohere")


def test_empty_string_resolver_key_falls_back_to_env_slot():
    # A present-but-empty key ("") from the resolver is treated as "no key" and falls back to the
    # env slot — pins the `keys[p] or cfg.x` behavior (empty string is falsy).
    s = Settings(_env_file=None, llm_provider="openai", openai_api_key="env-openai")
    cfg = resolve_model_config_for(s, tenant_id="t6",
                                   resolver=lambda tid, prov: "" if prov == "openai" else None)
    assert cfg.openai_api_key == "env-openai"
