from urllib.parse import urlsplit

from stoa.auth.proxy import validate_proxy_config
from stoa.config import Settings

# The single source of truth for the http-loopback exemption shared by EVERY https boot guard here
# (the __Host- session-cookie check + the OAuth-AS origin check) AND providers_registry's https
# discovery/metadata guard. Kept as ONE constant so a dev loopback that boots the AS also builds the
# login registry, and so the three guards can never drift apart. Secure cookies ARE permitted on
# http://localhost per the localhost exception, and dev needs the http loopback path.
LOCALHOST_HTTP_HOSTS = ("localhost", "127.0.0.1", "::1")

# Shared GUC name for the RLS-later switch. Referenced by the session hook AND
# a future policy migration — one constant so a typo can't silently disable isolation. The
# isolation key is the TENANT (matched by the inert denormalized tenant_id
# column an RLS policy would key on), NOT the human owner_id (which stays app-layer for sharing).
RLS_GUC_NAME = "app.current_tenant"


class AuthMisconfigured(Exception):
    """Fail-closed startup error with an actionable message."""


def validate_auth_config(settings: Settings) -> None:
    """Called at app creation. Refuses to boot on an unsafe/incomplete auth config."""
    validate_proxy_config(settings)  # raises ProxyGuardMisconfigured
    if settings.auth_mode != "none" and not settings.auth_session_secret:
        raise AuthMisconfigured(
            "AUTH_MODE is enabled but STOA_AUTH_SESSION_SECRET is unset (needed to sign browser "
            "sessions). Set a long random value. Refusing to start.")
    # OIDC provider-list guards, keyed on the PARSED provider list (never raw-string truthiness — that
    # was the zero-slug hole). provider_names is imported LAZILY (config.py is imported at module level
    # by providers_registry for LOCALHOST_HTTP_HOSTS, so a module-level import back would cycle).
    if settings.auth_mode == "oidc":
        from stoa.auth.providers_registry import provider_names
        names = provider_names(settings)
        # Zero-slug boot DoS (red-team B): a NON-EMPTY STOA_AUTH_OIDC_PROVIDERS that filters to ZERO
        # slugs (e.g. "," / " , " / ",,") parses to [] — build_registry's per-slug loop is then empty,
        # so the instance would boot with NO providers and 500 every login on names[0]. provider_names
        # returns the legacy ["stoa_idp"] for an EMPTY providers string, so an empty PARSED list can
        # ONLY mean a garbage non-empty value. Fail closed with an actionable message. (This is exactly
        # why Guard D below keys on the parsed list: ",".strip() is truthy, which let this slip past.)
        if not names:
            raise AuthMisconfigured(
                "AUTH_MODE=oidc has STOA_AUTH_OIDC_PROVIDERS set to a value that names ZERO providers "
                f"({settings.auth_oidc_providers!r} — only commas/whitespace). List at least one slug "
                "(e.g. 'federate'), or unset it to use the legacy single-provider path. Refusing to "
                "start.")
        # Guard D — multi-provider issuer relaxation, keyed on the PARSED list. On the MULTI-provider
        # path each connection carries its OWN STOA_AUTH_OIDC_<SLUG>_ISSUER (read by build_registry,
        # boot guard B below), so the legacy STOA_AUTH_OIDC_ISSUER is not required there — a non-empty
        # provider list satisfies "issuer present" (e.g. a Federate-only deploy: PROVIDERS=federate +
        # STOA_AUTH_OIDC_FEDERATE_ISSUER, no legacy issuer). Only the legacy single-provider path (empty
        # providers → the reserved ["stoa_idp"]) still requires the legacy issuer (this relaxation must
        # NOT weaken that) — build guard B then also enforces its client id.
        if names == ["stoa_idp"] and not settings.auth_oidc_issuer:
            raise AuthMisconfigured(
                "AUTH_MODE=oidc requires STOA_AUTH_OIDC_ISSUER (+ client id/secret) for the legacy "
                "single-provider path, OR STOA_AUTH_OIDC_PROVIDERS naming at least one OIDC connection "
                "(each with its own STOA_AUTH_OIDC_<SLUG>_ISSUER/_CLIENT_ID). Refusing to start.")
    if settings.auth_mode == "oidc":
        # The browser session rides a "__Host-"-prefixed cookie, which the __Host- prefix REQUIRES be Secure.
        # Over plain http:// the browser silently DROPS it → an infinite login loop with no error
        # (login redirects back, the cookie never sets, current_identity 401s, repeat). Fail closed
        # at boot instead of shipping an un-loginnable instance. localhost/127.0.0.1 http is exempt:
        # Secure cookies ARE allowed on http://localhost per the localhost exception, and dev
        # needs the http loopback path.
        parts = urlsplit(settings.auth_oidc_redirect_url or "")
        host = (parts.hostname or "").lower()
        if parts.scheme == "http" and host not in LOCALHOST_HTTP_HOSTS:
            raise AuthMisconfigured(
                "AUTH_MODE=oidc requires HTTPS: the __Host- session cookie is refused by browsers "
                "over http, so login silently loops. Set STOA_AUTH_OIDC_REDIRECT_URL to an https:// "
                "URL (or use a localhost tunnel for local testing). Refusing to start.")

    # Boot guard A — the OAuth AS MUST be served over HTTPS.
    # When the AS is active (oauth_as_enabled AND a real, non-none auth mode) it publishes its issuer,
    # authorize/token/register endpoints AND client redirect URIs at the public origin. OAuth 2.1
    # requires those be https (an http AS leaks codes/tokens on the wire and popular MCP clients refuse
    # a non-https issuer), so a plain-http public origin means the AS can't actually work — fail closed
    # at boot rather than advertising a broken/insecure AS. localhost/127.0.0.1/::1 http is exempt for
    # local dev (same loopback exception as the __Host- cookie check above). Imported lazily so this
    # low-level module doesn't take a module-load dependency on stoa.oauth.config (which imports
    # stoa.origins) — no cycle either way, but the lazy import keeps this file's imports minimal.
    from stoa.oauth.config import as_issuer_base, oauth_as_active
    if oauth_as_active(settings):
        base = urlsplit(as_issuer_base(settings))
        base_host = (base.hostname or "").lower()
        if base.scheme != "https" and base_host not in LOCALHOST_HTTP_HOSTS:
            raise AuthMisconfigured(
                "OAUTH_AS is enabled but the public origin is not https. The OAuth authorization "
                "server's endpoints and client redirect URIs MUST be served over https (OAuth 2.1; "
                "clients reject a non-https issuer). Set STOA_AUTH_PUBLIC_ORIGIN (or "
                "STOA_AUTH_OIDC_REDIRECT_URL) to an https:// origin. Refusing to start.")

    # Boot guard B — a bad/unbuildable OIDC login provider fails at BOOT, not on the first /login
    # (review finding #3). ProviderConfigError raised on the FIRST login request would
    # otherwise become an opaque 500 on every auth attempt, so we build the registry now and the
    # operator learns at startup exactly what to fix. This covers BOTH provider paths:
    #   - multi-provider (non-empty auth_oidc_providers): the reserved `stoa_idp` slug, or one
    #     missing its STOA_AUTH_OIDC_<SLUG>_* env / resolving a non-https discovery URL;
    #   - the legacy single-provider (empty auth_oidc_providers → stoa_idp): a config with an issuer
    #     but a MISSING client id. This legacy/Cognito path IS the deployed shape, and the existing
    #     issuer check above does NOT cover a missing client id — so without this it would boot OK yet
    #     500 on first login (exactly what this guard exists to prevent). build_registry validates BOTH
    #     paths (empty→stoa_idp's issuer+client-id check, non-empty→each slug), so calling it
    #     unconditionally for oidc mode makes them fail closed identically at boot.
    # authlib's oauth.register(server_metadata_url=...) is LAZY (no discovery fetch until first use),
    # so this stays fully offline.
    if settings.auth_mode == "oidc":
        from stoa.auth.providers_registry import ProviderConfigError, build_registry
        try:
            build_registry(settings)
        except ProviderConfigError as exc:
            raise AuthMisconfigured(
                f"AUTH_MODE=oidc has a misconfigured login provider: {exc} Set STOA_AUTH_OIDC_ISSUER + "
                "STOA_AUTH_OIDC_CLIENT_ID (legacy single-provider), or fix STOA_AUTH_OIDC_PROVIDERS and "
                "the matching per-provider STOA_AUTH_OIDC_<SLUG>_* env, so every provider is buildable. "
                "Refusing to start.") from exc

    # Boot guards A/B/C — the fail-closed trust-email guards (red-team: a naive trust-email is
    # exploitable). trust-email coerces email_verified=true, and account-linking is keyed on a GLOBAL
    # email, so a trust-email connection can silently hand a login a VERIFIED identity it never proved.
    # That is safe ONLY on a connection that (A) is explicitly declared to OWN its email namespace,
    # (B) has a real owner allowlist, and (C) is NOT in a pooled/multi-tenant deployment. trust-email
    # DEFAULTS OFF, so this whole block is inert unless an operator turns it on — the guards only bite a
    # config that has opted in to the danger. Gated on oidc mode: trust-email is a per-connection OIDC
    # policy read from ProviderPolicy, and it only has teeth on the OIDC login path (in proxy/none mode
    # the flag is inert), so evaluating it here mirrors boot guard B's oidc gating.
    if settings.auth_mode == "oidc":
        _validate_trust_email(settings)


def _validate_trust_email(settings: Settings) -> None:
    """Fail-closed boot guards A/B/C for the per-connection trust-email flag. Imports are LAZY (kept off
    this low-level module's import graph, matching boot guard B's pattern). No-op unless at least one
    configured connection has trust_email=true (default OFF)."""
    from stoa.auth.bootstrap import owner_allowlist
    from stoa.auth.provider_policy import build_policies
    from stoa.auth.providers_registry import provider_names
    import stoa.auth.bootstrap as bootstrap

    policies = build_policies(provider_names(settings))
    trust_slugs = [slug for slug, policy in policies.items() if policy.trust_email]
    if not trust_slugs:
        return  # default-off: nothing turned trust-email on → every guard is inert.

    # Guard C — MANAGED/POOLED REFUSAL (checked first: in a pooled deployment trust-email is refused
    # outright, no per-connection escape). A custom identity provisioner installed IS the reliable
    # signal that this is a pooled/multi-tenant deployment: the OSS engine installs no provisioner
    # (bootstrap._identity_provisioner is None → single-tenant), and the managed edition installs one
    # in create_managed_app step 4 BEFORE create_app (step 7) calls validate_auth_config, with
    # _assert_all_hooks_installed (step 6) guaranteeing it is present by then. In a pooled deployment
    # NO connection can safely own the GLOBAL email namespace across mutually-untrusting tenants, and
    # trust-email would let one tenant's IdP mint a verified email that account-linking matches into
    # another tenant — so refuse to boot. (This also fences ANY third-party custom provisioner, not
    # just managed, which is the correct fail-closed generalization.)
    if bootstrap._identity_provisioner is not None:
        raise AuthMisconfigured(
            "trust-email is enabled on OIDC connection(s) "
            f"{sorted(trust_slugs)}, but a custom identity provisioner is installed — this is a "
            "pooled/managed (multi-tenant) deployment, where no connection can own the GLOBAL email "
            "namespace across tenants and trust-email (which coerces email_verified for the global-"
            "email account-linking path) is a cross-tenant takeover vector. Remove the "
            "STOA_AUTH_OIDC_<SLUG>_TRUST_EMAIL flag(s). Refusing to start.")

    # Guard A — OWNED-DOMAIN GATE. trust-email is allowed ONLY on a connection that declares a NON-EMPTY
    # owned-email-domain list (STOA_AUTH_OIDC_<SLUG>_EMAIL_DOMAINS). That list IS the namespace-ownership
    # assertion (superseding the old domain-less EMAIL_NAMESPACE_OWNER boolean — red-team A: a domain-
    # less capability could coerce an OUT-of-namespace email to verified), and it now has teeth: it also
    # SCOPES the coercion in ProviderPolicy.apply. This generalizes the old `slug=="github"` string
    # reject: GitHub / GHE / any permissive social IdP / the legacy `stoa_idp` slug are all covered
    # because none would legitimately declare an owned-domain list, and a differently-slugged permissive
    # IdP can no longer slip past a per-name check.
    ungated = [slug for slug in trust_slugs if not policies[slug].email_domains]
    if ungated:
        raise AuthMisconfigured(
            "trust-email is enabled on OIDC connection(s) "
            f"{sorted(ungated)} that declare NO owned-email-domain list. trust-email coerces "
            "email_verified=true, and account-linking keys on a GLOBAL verified email, so it is safe "
            "ONLY on a directory that OWNS its email namespace (a real enterprise IdP, not a permissive/"
            "social one where anyone can present any address). Set STOA_AUTH_OIDC_<SLUG>_EMAIL_DOMAINS "
            "to the comma-separated domain(s) that connection owns (which also scopes the coercion to "
            "in-domain addresses), or remove its STOA_AUTH_OIDC_<SLUG>_TRUST_EMAIL. Refusing to start.")

    # Guard B — OWNER ALLOWLIST REQUIRED. With trust-email on and an EMPTY STOA_AUTH_OWNER_EMAILS, the
    # first login through this IdP would silently become the instance owner (trust-email makes its
    # email verified → owner-eligible, and the zero-config default crowns the first verified login).
    # Require the operator to name the owner out-of-band, so trust-email can't hand ownership to
    # whoever logs in first.
    if not owner_allowlist(settings):
        raise AuthMisconfigured(
            "trust-email is enabled on OIDC connection(s) "
            f"{sorted(trust_slugs)}, but STOA_AUTH_OWNER_EMAILS is empty. trust-email makes an "
            "otherwise-unverified email verified, so with a zero-config owner allowlist the FIRST "
            "login through this IdP would silently be crowned instance owner. Set STOA_AUTH_OWNER_"
            "EMAILS to the designated owner address(es). Refusing to start.")
