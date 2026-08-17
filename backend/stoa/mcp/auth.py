from __future__ import annotations

import logging
from dataclasses import dataclass, field

from mcp.server.auth.provider import AccessToken, TokenVerifier
from sqlalchemy.orm import Session

from stoa.auth.identity import Identity, resolve_none
from stoa.config import Settings

log = logging.getLogger(__name__)


class MCPAuthError(Exception):
    """A caller presented a credential we could not resolve. Maps to an MCP auth failure /
    tool error — never silently downgrade to the owner (fail-closed)."""


@dataclass
class _RequestShim:
    """The minimal object authorize_brain / token_for_request need: a `.headers` mapping carrying
    the bearer. Lets the MCP path reuse the EXACT existing token-confinement code unchanged, for
    both transports (stdio → empty headers → none-mode owner; http → the real bearer)."""
    headers: dict[str, str] = field(default_factory=dict)


def identity_and_request_for(settings: Settings, session: Session,
                             *, bearer: str | None) -> tuple[Identity, _RequestShim]:
    """Resolve an MCP caller into (Identity, request-shim) for authorize_brain.

    - none-mode (local stdio / machine trust): the implicit owner, empty-header shim.
    - non-none mode: require a valid PAT bearer → the persisted identity row; else MCPAuthError
      (fail-closed — never the owner). The shim carries the bearer so authorize_brain's
      scope/brain_scope confinement (token_for_request) works byte-identically to the HTTP path.

    Note: over MCP, `proxy` auth-mode ALSO requires a PAT bearer — there is no proxy-header
    identity path on the MCP transport (more restrictive than HTTP, fully fail-closed, intentional).
    """
    if settings.auth_mode == "none":
        return resolve_none(), _RequestShim(headers={})

    if not bearer:
        raise MCPAuthError("Not authenticated. Provide a stoa PAT as a Bearer token.")
    from stoa.auth.tokens import identity_from_bearer
    # MCP is an OAuth-token surface: opt in so an audience-bound oauth_access token resolves here
    # (identity_from_bearer defaults to PAT-only for /api). oauth_refresh stays rejected regardless.
    # `settings` threads the group-freshness ceiling so the caller's login-fresh groups (C3) reach
    # authorize_brain / visible_brain_ids on the MCP surface too.
    ident = identity_from_bearer(session, bearer, allow_oauth=True, settings=settings)
    if ident is None:
        raise MCPAuthError("Invalid or revoked token.")
    return ident, _RequestShim(headers={"authorization": f"Bearer {bearer}"})


def _bearer_req(token: str) -> _RequestShim:
    """A request-shim carrying `token` as a Bearer header, so token_for_request reads it exactly as
    on the HTTP path (ONE header-parsing codepath for both transports)."""
    return _RequestShim(headers={"authorization": f"Bearer {token}"})


class StoaTokenVerifier(TokenVerifier):
    """SDK hook for the mounted HTTP transport (RS-only path, AS off): validate a stoa PAT bearer →
    AccessToken, else None. Reuses identity_from_bearer (the same SHA-256 lookup as the HTTP API) so
    there is ONE token codepath. The AccessToken carries the PAT's scope + the identity subject so
    downstream tools map it to an Identity + authorize_brain.

    Token-kind + audience guards (PINNED):
      - A refresh token (kind "oauth_refresh") presented as a Bearer is REJECTED. identity_from_bearer
        resolves any live stoa_pat-prefixed token including a never-expiring refresh token, so without
        this a leaked refresh token would authenticate at the RS. Refresh tokens belong ONLY at the
        AS /token endpoint, never as an RS bearer.
      - An OAuth access token (kind "oauth_access") is accepted only if its RFC 8707 audience
        (oauth_resource) matches this RS's resource_url (when one is configured). A token minted for a
        different audience is rejected. Hand-minted PATs (kind "pat", oauth_resource None) are
        unaffected — they are not audience-bound.

    Resiliency: any lookup/DB error is caught and treated as an auth failure (return None) — the
    SDK never sees a raw exception, and an unresolvable credential fails closed (never the owner)."""

    def __init__(self, *, session_factory, resource_url: str | None = None):
        self._factory = session_factory
        self._resource_url = resource_url

    async def verify_token(self, token: str) -> AccessToken | None:
        from stoa.auth.tokens import identity_from_bearer, token_for_request
        from stoa.db import session_scope
        try:
            with session_scope(self._factory) as session:
                # Check the token row's KIND (and audience) FIRST, via a direct row lookup, BEFORE
                # identity_from_bearer — because identity_from_bearer stamps last_used_at, and a
                # credential we're about to REJECT (a refresh token, or a wrong-audience access
                # token) must not record a "use." (Mirrors provider.load_access_token, which checks
                # kind first for the same reason.) token_for_request does NOT stamp last_used_at.
                row = token_for_request(_bearer_req(token), session)
                if row is not None:
                    # A refresh token is NOT a bearer credential (PINNED): reject it at the RS.
                    if row.kind == "oauth_refresh":
                        return None
                    # RFC 8707 audience binding (PINNED): an OAuth access token minted for a DIFFERENT
                    # resource must not authenticate here. PATs (kind "pat") carry no audience → skip.
                    if (row.kind == "oauth_access" and self._resource_url is not None
                            and (row.oauth_resource or "") != self._resource_url):
                        return None
                # Guards passed → resolve the identity (this is where last_used_at is stamped).
                # allow_oauth=True: this RS bearer path accepts oauth_access (its kind/audience were
                # just checked above); the resolver still rejects oauth_refresh unconditionally.
                ident = identity_from_bearer(session, token, allow_oauth=True)
                if ident is None:
                    return None
                scope = row.scope if row else "read"
                return AccessToken(token=token, client_id=ident.subject,
                                   scopes=[scope], subject=ident.subject)
        except Exception:
            # Fail closed: a failed/unresolvable lookup is an auth failure, never the owner.
            # Log (ERROR + traceback) so a real DB/dependency outage is diagnosable rather than
            # indistinguishable from a bad token — the token itself is NOT in the message.
            log.exception("MCP token verification failed unexpectedly")
            return None
