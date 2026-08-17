from __future__ import annotations

from stoa.config import Settings
from stoa.origins import origin_of  # neutral low-level helper (no stoa.mcp cycle)


def oauth_as_active(settings: Settings) -> bool:
    """The OAuth AS runs only when explicitly enabled AND a real (non-none) auth mode is on.
    none-mode is single-user machine-trust — there is no human to consent, so the AS stays off."""
    return bool(settings.oauth_as_enabled) and settings.auth_mode != "none"


def as_issuer_base(settings: Settings) -> str:
    """The AS issuer origin (scheme://host[:port]) — MUST equal the public origin exactly
    (RFC 8414 issuer-match). Same derivation the RS discovery already uses."""
    return (settings.auth_public_origin
            or origin_of(settings.auth_oidc_redirect_url)
            or "http://localhost:8000")
