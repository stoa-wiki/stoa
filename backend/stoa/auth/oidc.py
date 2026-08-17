from __future__ import annotations

from authlib.integrations.starlette_client import OAuth

from stoa.config import Settings
from stoa.auth.identity import canonical_email
from stoa.auth.providers_registry import build_registry


def build_oauth(settings: Settings) -> OAuth:
    """Configure an Authlib OAuth registry from settings. With no `auth_oidc_providers` configured
    this registers the single legacy `stoa_idp` client (backward compatible); otherwise one client
    per configured provider slug. Delegates to build_registry so callers/tests are unaffected — the
    returned OAuth still exposes `.stoa_idp` on the single-provider path. The provider (Cognito/
    Google/Okta/Keycloak) is discovered from its issuer's well-known metadata — provider-agnostic."""
    return build_registry(settings)


def _is_insecure_id_token_alg(alg: str) -> bool:
    """True for an id_token signing algorithm that stoa MUST NOT honor: `none` (an UNSIGNED token) or
    any HS* (HMAC — the symmetric-key-confusion family, which a public-key RP cannot legitimately
    verify against a JWKS anyway). Everything else is an asymmetric family (RS*/PS*/ES*/EdDSA/…) and
    is KEPT, so a future asymmetric algorithm is never accidentally stripped (allow-what-isn't-known-
    bad, not a brittle positive list)."""
    a = alg.strip()
    return a.lower() == "none" or a.upper().startswith("HS")


async def secure_id_token_options(client) -> dict:
    """Defense-in-depth id_token hardening for the OIDC login callback (red-team C).

    Loads `client`'s discovery metadata — LAZILY / from authlib's request-time cache, NEVER a boot
    fetch (so offline boot is unaffected) — and returns the `claims_options` to hand
    `authorize_access_token`, while pinning the accepted signing algorithms in place:

    1. ALG PIN (residual reliance a): authlib's parse_id_token trusts the IdP-advertised
       `id_token_signing_alg_values_supported` verbatim, and joserfc will honor `none`/HS* if that
       list names them — so a hostile discovery document advertising `alg=none` would let an UNSIGNED
       token through (signature-bypass; confirmed against joserfc 1.7.2). The https-forced discovery
       URL already stops a NETWORK attacker from injecting such a doc; this closes the residual
       operator-trusted-but-hostile-metadata case by stripping `none`/HS* from the cached metadata
       IN PLACE (parse_id_token reads the same cached dict moments later). An empty result → authlib
       falls back to its safe ["RS256"] default. No legitimate deployment is affected: a real IdP
       signs id_tokens with an asymmetric alg, and authlib's flow cannot verify an HS* id_token at
       all (no oct key in the JWKS) — so nothing that works today is rejected.

    2. AUDIENCE PIN (residual reliance b): authlib otherwise enforces the audience only via the OIDC
       `azp` requirement. Passing an explicit `aud` option additionally requires the RP's own
       client_id to be a MEMBER of `aud`, rejecting a spec-invalid token whose `aud` omits our
       client_id but carries `azp=<our client_id>` (previously accepted). Per OIDC Core §3.1.3.7 a
       valid id_token MUST contain the client_id in `aud`, so this never rejects a spec-valid token
       (a list `aud` that merely ALSO names other parties still passes).

    3. The `iss` option is re-added from the discovery issuer — MUST be included, because passing ANY
       `claims_options` suppresses authlib's own default `{"iss": …}` injection; omitting it here
       would silently DISABLE issuer validation. Using `metadata["issuer"]` reproduces authlib's exact
       default, so issuer enforcement is unchanged (works with a non-root discovery override too).
    """
    metadata = await client.load_server_metadata()
    algs = metadata.get("id_token_signing_alg_values_supported")
    if algs:
        metadata["id_token_signing_alg_values_supported"] = [
            a for a in algs if not _is_insecure_id_token_alg(a)]
    options: dict = {}
    issuer = metadata.get("issuer")
    if issuer:
        options["iss"] = {"values": [issuer]}
    client_id = getattr(client, "client_id", None)
    if client_id:
        options["aud"] = {"values": [client_id]}
    return options


def _coerce_verified(value: object) -> bool:
    """Fail-closed coercion of an OIDC `email_verified` claim to a strict bool. Per OIDC this is a
    JSON boolean, but real providers (notably Cognito attribute passthrough) sometimes emit the
    STRING "true"/"false" — and a naive bool("false") is True, which would silently treat an
    UNVERIFIED email as verified (a direct account-takeover vector via the linking path). So only a
    real True, or the case-insensitive strings "true"/"1", count as verified; everything else
    (including any unexpected type) is False."""
    if value is True:
        return True
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1")
    return False


# Public alias so other auth modules (e.g. provider_policy) can reuse the exact fail-closed
# coercion without importing a private name. Same function, same behavior — the single source of
# truth for turning an OIDC `email_verified` claim into a strict bool.
coerce_verified = _coerce_verified


def identity_from_userinfo(userinfo: dict) -> tuple[str, str, str, bool]:
    """Extract (subject, email, display_name, email_verified) from an OIDC userinfo/id_token. `sub`
    is the stable key; email is the label (key-on-subject); email_verified gates whether
    this login may LINK to an existing identity that shares the email (account-takeover guard —
    see stoa.auth.linking). Missing/absent → unverified (fail-closed).

    The email is returned CANONICALIZED (lowercase + strip) so it agrees with the same-canonicalized
    invite key written at grant time — a mixed-case invite can't strand a later verified login.
    Only the email KEY is folded; display_name is passed through untouched."""
    return (str(userinfo["sub"]), canonical_email(userinfo.get("email", "")),
            userinfo.get("name", userinfo.get("email", "")),
            _coerce_verified(userinfo.get("email_verified", False)))
