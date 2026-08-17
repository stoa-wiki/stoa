"""Per-connection OIDC discovery-URL override + PKCE (S256) + https-metadata boot guard.

These extend the multi-provider registry (providers_registry.py):
- some enterprise IdPs (e.g. Amazon Federate) publish discovery at a NON-root path like
  `https://host/api/oauth2/v2/.well-known/openid-configuration`, so an explicit
  `STOA_AUTH_OIDC_<SLUG>_DISCOVERY_URL` override must win over the issuer-derived default;
- PKCE (`code_challenge_method=S256`) is enabled on every RP login (alongside the scope);
- a cleartext http:// metadata/JWKS fetch is an auth-bypass vector (a network attacker who MITMs it
  supplies the token-signing keys), so the RESOLVED server_metadata_url MUST be https — with the same
  localhost http exemption as auth/config.py's __Host-cookie guard.

Inspection note: the created authlib client exposes the resolved discovery URL as the private
`_server_metadata_url` attribute and the passed-through `client_kwargs` dict (both verified against
authlib 1.7.2); existing tests inspect `oauth.create_client(slug).client_id` the same way.
"""
from __future__ import annotations

import pytest

from stoa.config import Settings

_ROOT_ISSUER = "https://federate.example.com"
_NON_ROOT_DISCOVERY = "https://federate.example.com/api/oauth2/v2/.well-known/openid-configuration"


def _fed_env(monkeypatch, *, issuer=_ROOT_ISSUER, client_id="fed-cid", discovery_url=None):
    """Set the per-provider env for slug `fed`. monkeypatch isolates env per test."""
    if issuer is not None:
        monkeypatch.setenv("STOA_AUTH_OIDC_FED_ISSUER", issuer)
    monkeypatch.setenv("STOA_AUTH_OIDC_FED_CLIENT_ID", client_id)
    if discovery_url is not None:
        monkeypatch.setenv("STOA_AUTH_OIDC_FED_DISCOVERY_URL", discovery_url)


def test_discovery_url_override_wins_over_issuer_derived(monkeypatch):
    # An explicit non-root discovery URL (Federate shape) must be used verbatim, NOT the issuer-derived
    # root-path default.
    from stoa.auth.providers_registry import build_registry
    _fed_env(monkeypatch, discovery_url=_NON_ROOT_DISCOVERY)
    client = build_registry(Settings(auth_oidc_providers="fed")).create_client("fed")
    assert client._server_metadata_url == _NON_ROOT_DISCOVERY


def test_no_discovery_url_still_derives_from_issuer(monkeypatch):
    # Backward-compat: issuer only (no discovery override) → the standard root-path discovery URL,
    # byte-for-byte unchanged.
    from stoa.auth.providers_registry import build_registry
    _fed_env(monkeypatch, issuer=_ROOT_ISSUER)
    client = build_registry(Settings(auth_oidc_providers="fed")).create_client("fed")
    assert client._server_metadata_url == f"{_ROOT_ISSUER}/.well-known/openid-configuration"


def test_pkce_s256_enabled_alongside_scope(monkeypatch):
    from stoa.auth.providers_registry import build_registry
    _fed_env(monkeypatch)
    client = build_registry(Settings(auth_oidc_providers="fed")).create_client("fed")
    assert client.client_kwargs["code_challenge_method"] == "S256"
    assert client.client_kwargs["scope"] == "openid email profile"  # scope preserved


def test_http_discovery_url_non_localhost_raises(monkeypatch):
    from stoa.auth.providers_registry import build_registry, ProviderConfigError
    _fed_env(monkeypatch,
             discovery_url="http://federate.example.com/.well-known/openid-configuration")
    with pytest.raises(ProviderConfigError) as exc:
        build_registry(Settings(auth_oidc_providers="fed"))
    assert "https" in str(exc.value).lower()


def test_http_issuer_derived_non_localhost_raises(monkeypatch):
    # The https guard covers the issuer-derived path too (defense in depth) — an http issuer yields an
    # http discovery URL, which must be rejected.
    from stoa.auth.providers_registry import build_registry, ProviderConfigError
    _fed_env(monkeypatch, issuer="http://federate.example.com")
    with pytest.raises(ProviderConfigError) as exc:
        build_registry(Settings(auth_oidc_providers="fed"))
    assert "https" in str(exc.value).lower()


@pytest.mark.parametrize("discovery_url", [
    "http://localhost:9000/.well-known/openid-configuration",
    "http://127.0.0.1:9000/.well-known/openid-configuration",
])
def test_http_localhost_discovery_url_allowed(monkeypatch, discovery_url):
    # localhost/127.0.0.1 over http is the dev path — must NOT be blocked (mirrors the localhost
    # exemption in auth/config.py).
    from stoa.auth.providers_registry import build_registry
    _fed_env(monkeypatch, discovery_url=discovery_url)
    client = build_registry(Settings(auth_oidc_providers="fed")).create_client("fed")
    assert client._server_metadata_url == discovery_url
