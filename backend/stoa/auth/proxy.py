from __future__ import annotations

import hmac
import ipaddress

import jwt

from stoa.auth.identity import Identity
from stoa.config import Settings


class ProxyGuardMisconfigured(Exception):
    """Raised at startup when proxy mode is enabled without a safe provenance guard.
    The message is user-facing and actionable."""


def _has_guard(s: Settings) -> bool:
    return bool(s.auth_trusted_proxy_ips or s.auth_shared_secret or s.auth_jwt_jwks_url)


def validate_proxy_config(s: Settings) -> None:
    """Fail-closed startup check. Refuses to boot proxy mode unless a header is named AND at least
    one provenance guard is configured, and refuses the '*' peer without an explicit override."""
    if s.auth_mode != "proxy":
        return
    if not s.auth_proxy_header and not s.auth_jwt_jwks_url:
        raise ProxyGuardMisconfigured(
            "AUTH_MODE=proxy requires STOA_AUTH_PROXY_HEADER (the identity header your gateway "
            "sets, e.g. X-Auth-Request-Email) unless a JWT guard (STOA_AUTH_JWT_JWKS_URL) provides "
            "identity. Refusing to start.")
    if s.auth_proxy_header and "_" in s.auth_proxy_header:
        raise ProxyGuardMisconfigured(
            f"STOA_AUTH_PROXY_HEADER must be hyphenated, not '{s.auth_proxy_header}' "
            "(underscore variants enable header smuggling). Refusing to start.")
    if not _has_guard(s):
        raise ProxyGuardMisconfigured(
            "AUTH_MODE=proxy requires a provenance guard so the identity header cannot be spoofed: "
            "set one of STOA_AUTH_TRUSTED_PROXY_IPS, STOA_AUTH_SHARED_SECRET, or STOA_AUTH_JWT_JWKS_URL. "
            "Refusing to start.")
    if s.auth_trusted_proxy_ips.strip() == "*" and not s.auth_allow_untrusted_proxy:
        raise ProxyGuardMisconfigured(
            "STOA_AUTH_TRUSTED_PROXY_IPS='*' trusts every peer (disables the guard). Set "
            "STOA_AUTH_ALLOW_UNTRUSTED_PROXY=true to accept this risk explicitly. Refusing to start.")


def peer_trusted(s: Settings, peer_ip: str) -> bool:
    raw = s.auth_trusted_proxy_ips.strip()
    if not raw:
        return False
    if raw == "*":
        return bool(s.auth_allow_untrusted_proxy)
    try:
        ip = ipaddress.ip_address(peer_ip)
    except ValueError:
        return False
    for part in (p.strip() for p in raw.split(",") if p.strip()):
        try:
            if ip in ipaddress.ip_network(part, strict=False):
                return True
        except ValueError:
            continue
    return False


def _header_value(headers: dict, name: str) -> str:
    want = name.lower()
    for k, v in headers.items():
        if k.lower() == want:
            return v
    return ""


def _resolve_jwt_key(s: Settings, token: str):
    """Fetch the signing key for `token` from the configured JWKS endpoint (PyJWKClient handles
    fetch, cache, and key rotation). Factored out so tests can monkeypatch it with a local key."""
    from jwt import PyJWKClient
    return PyJWKClient(s.auth_jwt_jwks_url).get_signing_key_from_jwt(token).key


def verify_proxy_jwt(s: Settings, headers: dict) -> dict | None:
    """Verify the signed assertion (e.g. Cloudflare Access `Cf-Access-Jwt-Assertion`). Returns the
    verified claims dict, or None if absent/invalid. Fail-closed: ANY error → None (never trust an
    unverified token). aud/iss are enforced only when configured."""
    token = _header_value(headers, s.auth_jwt_header)
    if not token:
        return None
    try:
        key = _resolve_jwt_key(s, token)
        return jwt.decode(
            token, key, algorithms=["RS256"],
            audience=s.auth_jwt_audience or None,
            issuer=s.auth_jwt_issuer or None,
            options={"verify_aud": bool(s.auth_jwt_audience),
                     "verify_iss": bool(s.auth_jwt_issuer)},
        )
    except Exception:
        return None


def read_proxy_identity(s: Settings, headers: dict, peer_ip: str) -> Identity | None:
    """Return the asserted identity ONLY if EVERY configured provenance guard passes; else None
    (treated as unauthenticated). Guards are AND-combined and fail-closed — no configured guard may
    be silently skipped. Header lookup is case-insensitive; underscore variants never read.

    Identity source: when a JWT guard is configured, identity comes from the VERIFIED claims (keyed
    on the stable `sub` — key-on-subject); otherwise from the configured identity header
    (proxy header mode keys on the email header, since a plain gateway exposes no separate subject —
    changing a user's proxy email re-keys their identity)."""
    # Guard 1: trusted-proxy IP allowlist (when configured).
    if s.auth_trusted_proxy_ips and not peer_trusted(s, peer_ip):
        return None
    # Guard 2: shared secret the proxy injects (constant-time compare, when configured).
    if s.auth_shared_secret:
        presented = _header_value(headers, s.auth_shared_secret_header)
        if not presented or not hmac.compare_digest(presented, s.auth_shared_secret):
            return None
    # Guard 3: signed JWT assertion (when configured) — also the identity source.
    if s.auth_jwt_jwks_url:
        claims = verify_proxy_jwt(s, headers)
        if claims is None:
            return None
        subject = str(claims.get("sub") or claims.get("email") or "")
        if not subject:
            return None
        email = claims.get("email", "")
        return Identity(subject=f"oidc|{subject}", email=email,
                        display_name=email or subject, source="proxy")
    # No JWT guard: identity comes from the configured plaintext identity header (IP/secret proved
    # provenance above). auth_proxy_header is guaranteed set here by validate_proxy_config.
    value = _header_value(headers, s.auth_proxy_header)
    if not value:
        return None
    return Identity(subject=f"proxy|{value}", email=value, display_name=value, source="proxy")
