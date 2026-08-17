"""Multi-provider OIDC client registry.

stoa can delegate login to MORE than one identity provider (IdP) at once — e.g. "log in with
Google" AND "log in with Okta" side by side — so a self-hosted instance's users can bring whichever
account they already have. Each provider is an authlib OAuth client keyed by a short "slug" (its
name in the registry, e.g. `google`). Account-linking (same human across providers) is handled
downstream in stoa.auth.linking, keyed on the IdP's stable subject + a VERIFIED email.

Config model
------------
- `settings.auth_oidc_providers` empty  → register the single legacy `stoa_idp` client from the
  existing `auth_oidc_*` settings (100% backward compatible; the deployed Cognito demo is this path).
- non-empty (comma-separated slugs)     → register ONE client per slug, reading that provider's
  config from the ENVIRONMENT: `STOA_AUTH_OIDC_<SLUG>_ISSUER` / `_CLIENT_ID` / `_CLIENT_SECRET`.
  (The pydantic Settings model can't declare fields for arbitrary/unknown provider slugs, so per-
  provider config is read straight from os.environ here — documented, deliberate.)

The REQUESTED authorization scope is per-connection too: `STOA_AUTH_OIDC_<SLUG>_SCOPES` (space-
separated). Unset → the default `_OIDC_SCOPE` (`"openid email profile"`), so every existing
deployment — incl. the legacy single-provider `stoa_idp`/Cognito path — is byte-identical. Some
enterprise IdPs advertise only `scopes_supported: ["openid"]` (e.g. Amazon Federate) and reject the
extras with `invalid_scope`; others don't offer `profile`, so the operator narrows the request per
connection. This is ONLY the requested `scope` on the authorization request — it does NOT touch
id_token VALIDATION (the RS256 alg pin + aud/iss pins in oidc.secure_id_token_options).

Permissive / non-OIDC-compliant providers (GitHub, GitHub Enterprise, any social IdP) are NOT specially
name-rejected here anymore. The account-takeover vector they pose — smuggling an UNVERIFIED email
through as verified into the GLOBAL-email linking path — is closed structurally instead: a connection's
`email_verified` is fail-closed (a provider that asserts nothing → unverified → NOT a linking key), and
the ONLY way to override that is the per-connection trust-email flag, which is default-OFF, boot-gated
behind a non-empty owned-email-domain list (`STOA_AUTH_OIDC_<SLUG>_EMAIL_DOMAINS`) + an owner allowlist
+ a non-pooled deployment, AND domain-scoped so it can only ever coerce an IN-namespace address (see
stoa.auth.config.validate_auth_config + stoa.auth.provider_policy). None of GitHub/GHE/social would
legitimately declare an owned-domain list, so the generalized gate covers them all — no fragile
per-name string check that a differently-slugged permissive IdP could slip past.
"""
from __future__ import annotations

import os
from urllib.parse import urlsplit

from authlib.integrations.starlette_client import OAuth

# The http-loopback exemption is shared with auth/config.py's https boot guards (ONE constant so the
# discovery/metadata guard and the __Host-cookie/OAuth-AS guards can never drift). config.py imports
# providers_registry only LAZILY (inside validate_auth_config), so this module-level import is
# cycle-free.
from stoa.auth.config import LOCALHOST_HTTP_HOSTS
from stoa.config import Settings

_OIDC_SCOPE = "openid email profile"
# Nonce robustness (load-bearing — do NOT drop `openid`): authlib auto-GENERATES a `nonce` at login
# and VERIFIES it in parse_id_token ONLY because the requested scope contains `openid` (see authlib's
# _create_oauth2_authorization_url + AsyncOpenIDMixin.parse_id_token). Nonce enforcement is therefore
# IMPLICIT in this scope — if a future edit removed `openid`, id_token replay/CSRF protection would
# vanish silently with no failing test. Pin it here so that removal fails LOUDLY at import time rather
# than degrading auth quietly. An explicit `raise` (NOT `assert`) so the guard survives `python -O` /
# PYTHONOPTIMIZE, where `assert` statements are stripped and the check would silently vanish.
# (Exercised end-to-end by tests/test_oidc_validation_real_authlib.py.)
if "openid" not in _OIDC_SCOPE.split():
    raise RuntimeError(
        "OIDC scope must include 'openid' — authlib's nonce generation/verification depends on it")


def _resolve_scope(slug: str) -> str:
    """The requested OAuth scope string for connection `slug`, from `STOA_AUTH_OIDC_<SLUG>_SCOPES`
    (space-separated). Unset or blank → the default `_OIDC_SCOPE` ("openid email profile"), so every
    existing deployment (incl. the legacy `stoa_idp` connection) is byte-identical.

    Normalized sanely: whitespace collapsed (split→join). `openid` is GUARANTEED present — prepended
    if an operator omits it — because authlib auto-generates AND verifies the OIDC `nonce` ONLY when
    the requested scope contains `openid` (see the `_OIDC_SCOPE` note above); a scope missing it would
    silently disable id_token replay/CSRF protection. This shapes ONLY the authorization request's
    `scope` param — token validation (alg/aud/iss/nonce/exp) in oidc.secure_id_token_options is
    untouched."""
    raw = os.environ.get(f"STOA_AUTH_OIDC_{slug.upper()}_SCOPES")
    if raw is None or not raw.strip():
        return _OIDC_SCOPE
    scopes = raw.split()  # split() with no args collapses arbitrary whitespace + drops empties
    if "openid" not in scopes:
        scopes = ["openid", *scopes]
    return " ".join(scopes)


class ProviderConfigError(ValueError):
    """A configured provider slug can't be registered (missing env config, or a reserved slug like
    `stoa_idp` on the multi-provider path). Fail-closed + actionable: the operator sees exactly what to
    fix, and a misconfigured provider never silently degrades into an insecure login path."""


def provider_names(settings: Settings) -> list[str]:
    """The configured login-provider slugs, in order. Empty `auth_oidc_providers` → the single
    legacy `["stoa_idp"]` (backward compatible). The FIRST entry is the default provider the login
    route falls back to when none is requested."""
    raw = (settings.auth_oidc_providers or "").strip()
    if not raw:
        return ["stoa_idp"]
    return [slug.strip() for slug in raw.split(",") if slug.strip()]


def _register_provider(oauth: OAuth, slug: str, *, issuer: str, client_id: str,
                       client_secret: str, discovery_url: str | None = None) -> None:
    """Register one OIDC client. Raises ProviderConfigError (fail-closed) for a slug missing its
    issuer/id, or a resolved non-https discovery/metadata URL.

    `discovery_url` (optional) overrides the issuer-derived metadata URL — some enterprise IdPs
    (e.g. Amazon Federate) publish discovery at a NON-root path, so the operator points us straight
    at it. When unset (or empty) we fall back to the standard `{issuer}/.well-known/openid-
    configuration`, so default behavior is unchanged.

    The RESOLVED metadata URL MUST be https: a cleartext http discovery/JWKS fetch is an auth-bypass
    vector — a network attacker who MITMs it supplies the token-signing keys. localhost http is
    exempt for local dev (same host set as the __Host-cookie / OAuth-AS guards in auth/config.py).

    NOTE: this no longer name-rejects GitHub/permissive IdPs — the unverified-email takeover vector is
    closed structurally (fail-closed email_verified + the boot-gated, capability-fenced trust-email
    flag; see the module docstring + stoa.auth.config), which generalizes to ANY permissive slug.

    PKCE (`code_challenge_method=S256`) is enabled on the RP login via client_kwargs — a public-
    client-grade defense against authorization-code interception, harmless for confidential clients.
    (This is the RP direction only; stoa's separate OAuth-AS-for-MCP code is untouched.)

    The REQUESTED `scope` is resolved per-connection (`_resolve_scope(slug)` reads
    `STOA_AUTH_OIDC_<SLUG>_SCOPES`, defaulting to `_OIDC_SCOPE` when unset), so a provider that
    advertises only `["openid"]` (e.g. Federate) can be narrowed without changing any other
    connection. This is the authorization-request scope only; id_token validation is unchanged."""
    if not issuer or not client_id:
        raise ProviderConfigError(
            f"OIDC provider '{slug}' is configured but missing its issuer/client id. Set "
            f"STOA_AUTH_OIDC_{slug.upper()}_ISSUER and STOA_AUTH_OIDC_{slug.upper()}_CLIENT_ID.")
    server_metadata_url = discovery_url or f"{issuer.rstrip('/')}/.well-known/openid-configuration"
    parts = urlsplit(server_metadata_url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" and not (parts.scheme == "http" and host in LOCALHOST_HTTP_HOSTS):
        raise ProviderConfigError(
            f"OIDC provider '{slug}' resolved a non-https discovery/metadata URL "
            f"({server_metadata_url!r}). A cleartext http metadata/JWKS fetch lets a network "
            f"attacker supply the token-signing keys (auth bypass), so it is refused. Set "
            f"STOA_AUTH_OIDC_{slug.upper()}_ISSUER (or STOA_AUTH_OIDC_{slug.upper()}_DISCOVERY_URL) "
            f"to an https:// URL. (http://localhost is exempt for local dev.)")
    oauth.register(
        name=slug,
        client_id=client_id,
        client_secret=client_secret,
        server_metadata_url=server_metadata_url,
        client_kwargs={"scope": _resolve_scope(slug), "code_challenge_method": "S256"},
    )


def build_registry(settings: Settings) -> OAuth:
    """Build an authlib OAuth registry with one client per configured provider. On the empty-
    providers path this registers exactly the legacy `stoa_idp` client (byte-for-byte the previous
    build_oauth behavior) so existing callers/tests are unaffected."""
    oauth = OAuth()
    names = provider_names(settings)
    if names == ["stoa_idp"]:
        # Legacy single-provider path — configured via the first-class auth_oidc_* settings.
        _register_provider(oauth, "stoa_idp", issuer=settings.auth_oidc_issuer,
                            client_id=settings.auth_oidc_client_id,
                            client_secret=settings.auth_oidc_client_secret)
        return oauth
    for slug in names:
        # `stoa_idp` is the reserved legacy single-provider slug. On this multi-provider path it would
        # route a 2nd IdP through linking.py's step-1c raw-subject adoption (get_identity_by_subject(
        # subject) for provider=="stoa_idp") — unsafe, because a raw `sub` is unique only WITHIN a
        # provider, so two providers could collide onto one human. Reject it at boot (fail-closed).
        # The empty-providers legacy path registers stoa_idp OUTSIDE this loop and is deliberately
        # unaffected.
        if slug.lower() == "stoa_idp":
            raise ProviderConfigError(
                "'stoa_idp' is the reserved legacy single-provider slug; choose a different slug for "
                "a configured provider.")
        env = slug.upper()
        _register_provider(
            oauth, slug,
            issuer=os.environ.get(f"STOA_AUTH_OIDC_{env}_ISSUER", ""),
            client_id=os.environ.get(f"STOA_AUTH_OIDC_{env}_CLIENT_ID", ""),
            client_secret=os.environ.get(f"STOA_AUTH_OIDC_{env}_CLIENT_SECRET", ""),
            # Optional per-provider discovery override for IdPs that publish at a non-root path
            # (e.g. Amazon Federate). Empty/unset → issuer-derived default (unchanged).
            discovery_url=os.environ.get(f"STOA_AUTH_OIDC_{env}_DISCOVERY_URL", "") or None)
    return oauth
