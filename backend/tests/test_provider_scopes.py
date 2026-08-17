"""Per-connection OIDC requested-scope override (additive, default-off).

stoa's OIDC connector historically hardcoded the requested authorization scope `"openid email
profile"` for EVERY provider. But some enterprise IdPs advertise only `scopes_supported: ["openid"]`
(notably Amazon Federate) and reject the extras with `invalid_scope`; others don't offer `profile`.
So the REQUESTED scope must be per-connection configurable via `STOA_AUTH_OIDC_<SLUG>_SCOPES`
(space-separated). Unset → the historic default, so every existing deployment (incl. the legacy
single-provider `stoa_idp`/Cognito path) is byte-identical.

This is ONLY about the `scope` parameter on the authorization request. It must NOT touch id_token
VALIDATION (the RS256 alg pin + aud/iss pins in oidc.secure_id_token_options), and `openid` is always
guaranteed present so authlib's nonce generation/verification (which keys on `openid`) can never be
silently disabled by a misconfigured value.
"""
from __future__ import annotations

import asyncio

from stoa.config import Settings

_DEFAULT_SCOPE = "openid email profile"


def _cfg_env(monkeypatch, slug, *, issuer="https://idp.example.com", client_id="cid"):
    """Minimal per-connection env so a slug registers. monkeypatch isolates env per test."""
    env = slug.upper()
    monkeypatch.setenv(f"STOA_AUTH_OIDC_{env}_ISSUER", issuer)
    monkeypatch.setenv(f"STOA_AUTH_OIDC_{env}_CLIENT_ID", client_id)


def _scope_of(oauth, slug):
    return oauth.create_client(slug).client_kwargs["scope"]


# --- default (unset) is byte-identical to the historic hardcoded scope ----------------------------

def test_default_scope_when_unset_multiprovider(monkeypatch):
    # A configured slug with NO _SCOPES var → the historic default, byte-for-byte.
    from stoa.auth.providers_registry import build_registry
    monkeypatch.delenv("STOA_AUTH_OIDC_FED_SCOPES", raising=False)
    _cfg_env(monkeypatch, "fed")
    oauth = build_registry(Settings(auth_oidc_providers="fed"))
    assert _scope_of(oauth, "fed") == _DEFAULT_SCOPE


def test_default_scope_when_unset_legacy_single_provider(monkeypatch):
    # The legacy empty-providers path (single `stoa_idp` client, the deployed Cognito shape) with no
    # _SCOPES var → the historic default. Byte-identical for every existing deployment.
    from stoa.auth.providers_registry import build_registry
    monkeypatch.delenv("STOA_AUTH_OIDC_STOA_IDP_SCOPES", raising=False)
    oauth = build_registry(Settings(auth_oidc_issuer="https://idp", auth_oidc_client_id="c"))
    assert _scope_of(oauth, "stoa_idp") == _DEFAULT_SCOPE


# --- per-connection override ----------------------------------------------------------------------

def test_per_connection_scopes_override_multiprovider(monkeypatch):
    # Federate advertises only ["openid"] — request exactly that for the fed connection.
    from stoa.auth.providers_registry import build_registry
    _cfg_env(monkeypatch, "fed")
    monkeypatch.setenv("STOA_AUTH_OIDC_FED_SCOPES", "openid")
    oauth = build_registry(Settings(auth_oidc_providers="fed"))
    assert _scope_of(oauth, "fed") == "openid"


def test_scopes_var_is_per_connection_isolated(monkeypatch):
    # fed gets its narrowed scope; a SECOND provider (okta) without the var still gets the default.
    from stoa.auth.providers_registry import build_registry
    _cfg_env(monkeypatch, "fed")
    _cfg_env(monkeypatch, "okta", issuer="https://acme.okta.com")
    monkeypatch.setenv("STOA_AUTH_OIDC_FED_SCOPES", "openid")
    monkeypatch.delenv("STOA_AUTH_OIDC_OKTA_SCOPES", raising=False)
    oauth = build_registry(Settings(auth_oidc_providers="fed,okta"))
    assert _scope_of(oauth, "fed") == "openid"
    assert _scope_of(oauth, "okta") == _DEFAULT_SCOPE


def test_per_connection_scopes_override_legacy_single_provider(monkeypatch):
    # The legacy stoa_idp connection is configurable too, via STOA_AUTH_OIDC_STOA_IDP_SCOPES.
    from stoa.auth.providers_registry import build_registry
    monkeypatch.setenv("STOA_AUTH_OIDC_STOA_IDP_SCOPES", "openid email")
    oauth = build_registry(Settings(auth_oidc_issuer="https://idp", auth_oidc_client_id="c"))
    assert _scope_of(oauth, "stoa_idp") == "openid email"


# --- normalization: collapse whitespace, guarantee `openid` ---------------------------------------

def test_scopes_whitespace_is_collapsed(monkeypatch):
    from stoa.auth.providers_registry import build_registry
    _cfg_env(monkeypatch, "fed")
    monkeypatch.setenv("STOA_AUTH_OIDC_FED_SCOPES", "  openid   email  ")
    oauth = build_registry(Settings(auth_oidc_providers="fed"))
    assert _scope_of(oauth, "fed") == "openid email"


def test_scopes_blank_value_falls_back_to_default(monkeypatch):
    # A whitespace-only value is treated as unset → the historic default (no empty scope request).
    from stoa.auth.providers_registry import build_registry
    _cfg_env(monkeypatch, "fed")
    monkeypatch.setenv("STOA_AUTH_OIDC_FED_SCOPES", "   ")
    oauth = build_registry(Settings(auth_oidc_providers="fed"))
    assert _scope_of(oauth, "fed") == _DEFAULT_SCOPE


def test_scopes_guarantees_openid_is_present(monkeypatch):
    # SECURITY (nonce-robustness): if an operator omits `openid`, it is prepended — authlib's nonce
    # generation/verification keys on `openid` in the scope, so it must never be silently absent.
    from stoa.auth.providers_registry import build_registry
    _cfg_env(monkeypatch, "fed")
    monkeypatch.setenv("STOA_AUTH_OIDC_FED_SCOPES", "email")
    oauth = build_registry(Settings(auth_oidc_providers="fed"))
    scope = _scope_of(oauth, "fed")
    assert scope.split()[0] == "openid"       # prepended
    assert scope == "openid email"


def test_scopes_no_duplicate_openid(monkeypatch):
    # A value that already includes `openid` is not doubled up.
    from stoa.auth.providers_registry import build_registry
    _cfg_env(monkeypatch, "fed")
    monkeypatch.setenv("STOA_AUTH_OIDC_FED_SCOPES", "openid profile")
    oauth = build_registry(Settings(auth_oidc_providers="fed"))
    assert _scope_of(oauth, "fed").split().count("openid") == 1


# --- PKCE and the rest of client_kwargs are untouched by the scope change -------------------------

def test_pkce_s256_still_present_with_custom_scope(monkeypatch):
    from stoa.auth.providers_registry import build_registry
    _cfg_env(monkeypatch, "fed")
    monkeypatch.setenv("STOA_AUTH_OIDC_FED_SCOPES", "openid")
    client = build_registry(Settings(auth_oidc_providers="fed")).create_client("fed")
    assert client.client_kwargs["code_challenge_method"] == "S256"
    assert client.client_kwargs["scope"] == "openid"


# --- token VALIDATION is orthogonal to the requested scope ----------------------------------------

class _FakeClient:
    """A minimal stand-in for an authlib client for secure_id_token_options: it only needs
    `client_id` and an async `load_server_metadata`."""

    def __init__(self, metadata):
        self.client_id = "cid"
        self._metadata = metadata

    async def load_server_metadata(self):
        return self._metadata


def test_scope_config_does_not_alter_id_token_validation_options(monkeypatch):
    # The per-connection scope only affects the AUTHORIZATION-request `scope` param. id_token
    # validation (secure_id_token_options: RS256-only alg pin + aud/iss pins) is a pure function of
    # the discovery metadata + client_id — independent of the requested scope. Assert the options are
    # byte-identical whether or not _SCOPES is set, and that the alg pin still strips none/HS*.
    from stoa.auth.oidc import secure_id_token_options
    md = {"issuer": "https://idp.test",
          "id_token_signing_alg_values_supported": ["RS256", "none", "HS256"]}

    monkeypatch.delenv("STOA_AUTH_OIDC_FED_SCOPES", raising=False)
    opts_unset = asyncio.run(secure_id_token_options(_FakeClient(dict(md))))

    monkeypatch.setenv("STOA_AUTH_OIDC_FED_SCOPES", "openid")
    opts_set = asyncio.run(secure_id_token_options(_FakeClient(dict(md))))

    assert opts_unset == opts_set
    # The pins are intact and unchanged by scope config.
    assert opts_unset["aud"] == {"values": ["cid"]}
    assert opts_unset["iss"] == {"values": ["https://idp.test"]}
    # And the alg pin still strips the insecure algs (none/HS*), leaving RS256.
    fresh = dict(md)
    asyncio.run(secure_id_token_options(_type_hint := _FakeClient(fresh)))
    assert fresh["id_token_signing_alg_values_supported"] == ["RS256"]
