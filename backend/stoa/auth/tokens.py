from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from stoa.auth.identity import Identity, effective_groups_max_age, fresh_groups
from stoa.config import Settings
from stoa.models import ApiToken, Identity as IdentityRow

PREFIX = "stoa_pat"


def hash_token(raw: str) -> str:
    """SHA-256 hex. A fast hash is correct here — the token is already high-entropy (unlike a
    password), so a slow KDF adds latency for no security gain."""
    return hashlib.sha256(raw.encode()).hexdigest()


def mint_token(session: Session, identity_id: uuid.UUID, name: str, scope: str = "read",
               brain_scope: uuid.UUID | None = None,
               expires_at: datetime | None = None) -> tuple[str, ApiToken]:
    """Create a token. Returns (raw_token, row). The raw token is shown ONCE and never stored;
    only its hash persists. `expires_at` (optional) makes the token time-bounded — after it,
    identity_from_bearer rejects it; None = never expires."""
    raw = f"{PREFIX}_{secrets.token_urlsafe(32)}"
    row = ApiToken(identity_id=identity_id, token_hash=hash_token(raw), prefix=PREFIX,
                   last4=raw[-4:], name=name, scope=scope, brain_scope=brain_scope,
                   expires_at=expires_at)
    session.add(row)
    return raw, row


def identity_from_bearer(session: Session, raw: str, *, allow_oauth: bool = False,
                         settings: Settings | None = None) -> Identity | None:
    """Resolve a bearer token to an Identity, or None if unknown/revoked/expired. Stamps
    last_used_at. Scope is carried on the Identity via source='token' + attributes for the caller.

    C3 groups: when `settings` is supplied, the identity row's login-fresh group snapshot is carried on
    the returned Identity (freshness-filtered once here — the same resolution-time gate as _persisted),
    so a PAT / OAuth-access caller reaches a group-shared brain on the token surface too. When
    `settings` is None (a caller not exercising groups, e.g. the RS token-verifier that discards the
    Identity) groups fail-closed EMPTY — never a silent grant.

    Token-KIND gate (allow_oauth, red-team CRITICAL). The `stoa_pat` PREFIX is SHARED by
    hand-minted PATs (kind "pat") and OAuth access/refresh tokens (kind "oauth_access"/"oauth_refresh"),
    so a hash lookup alone would let an OAuth token authenticate ANY surface this resolver feeds. The
    default is fail-closed PAT-only: every `/api` bearer path (current_identity) is automatically
    OAuth-rejected without opting in.
    The kind check is an ALLOWLIST (fail-closed): accept ONLY the kinds explicitly permitted on this
    surface, reject everything else. It is NOT a denylist ("reject refresh/access, accept the rest"),
    because that fails OPEN — a future/unknown kind (a device-code or service token added later, an
    empty string) would silently authenticate the whole /api surface. This mirrors the shape of
    OAuthProvider.load_access_token / load_refresh, which also allowlist their one expected kind.
      - kind "pat" → always accepted (subject to the revoked/expired checks below).
      - kind "oauth_access" → accepted ONLY when allow_oauth is True (the MCP surfaces opt in; /api does not).
      - kind "oauth_refresh" (a refresh token is never a bearer credential — it belongs only at the AS
        /token endpoint) AND any unexpected/future kind → ALWAYS None, even with allow_oauth=True.
    The kind check runs AFTER confirming the row exists / isn't revoked / isn't expired but BEFORE
    stamping last_used_at, so a token we're about to REJECT does not record a "use" (mirrors
    StoaTokenVerifier / OAuthProvider.load_access_token)."""
    if not raw or not raw.startswith(PREFIX):
        return None
    row = session.execute(
        select(ApiToken).where(ApiToken.token_hash == hash_token(raw))).scalars().first()
    if row is None or row.revoked_at is not None:
        return None
    now = datetime.now(timezone.utc)
    if row.expires_at is not None and row.expires_at < now:
        return None
    # KIND gate — ALLOWLIST (fail-closed), BEFORE stamping (never stamp a token we reject). Accept
    # ONLY the kinds explicitly permitted here; an unknown/future kind (device-code, service token,
    # empty string) must NOT silently authenticate — matches load_access_token / load_refresh, which
    # also allowlist their one expected kind.
    if row.kind == "pat":
        pass
    elif row.kind == "oauth_access" and allow_oauth:
        pass
    else:
        return None
    row.last_used_at = now
    ir = session.get(IdentityRow, row.identity_id)
    if ir is None:
        return None
    groups = (fresh_groups(ir.groups, ir.groups_stamped_at, effective_groups_max_age(settings))
              if settings is not None else ())
    return Identity(subject=ir.subject, email=ir.email, display_name=ir.display_name,
                    is_owner=ir.is_owner, source="token", groups=groups)


def token_for_request(request, session: Session) -> ApiToken | None:
    """The live (non-revoked) bearer token row on this request, or None (no bearer / unknown /
    revoked). ONE source of truth for the presenting token so authorize_brain reads both `.scope`
    (read/write) and `.brain_scope` (single-brain confinement) from a single lookup — instead of
    re-reading the header and re-querying per field.

    `request is None` (a no-context caller — e.g. a resolve_brain path reached without a request
    shim) has no bearer header, so it resolves to None (fail-closed: no request → no token → the
    scope helpers report unconfined/read, never a crash)."""
    if request is None:
        return None
    h = request.headers.get("authorization", "")
    if not h.lower().startswith("bearer "):
        return None
    row = session.execute(select(ApiToken).where(
        ApiToken.token_hash == hash_token(h[7:].strip()))).scalars().first()
    return row if row and row.revoked_at is None else None


def token_scope_for_request(request, session: Session) -> str:
    """The scope of the bearer token on this request ('read'|'write'), or 'read' if none/absent."""
    row = token_for_request(request, session)
    return row.scope if row else "read"


def token_brain_scope_for_request(request, session: Session) -> uuid.UUID | None:
    """The brain_scope of the bearer token on this request (None = all the identity's brains, or no
    bearer). Used to confine a brain-scoped PAT to its single brain."""
    row = token_for_request(request, session)
    return row.brain_scope if row else None


def confine_to_token_scope(visible: set[uuid.UUID], request, session: Session) -> set[uuid.UUID]:
    """Confine a visible-brain set to the presenting token's brain_scope. A brain-scoped PAT
    may only see its ONE brain; an unscoped token / no bearer (scope None) is unconfined. This is the
    single greppable invariant every visible_brain_ids consumer on a token-authenticated read surface
    must apply, so a brain-scoped PAT can never enumerate or read a sibling brain."""
    scope = token_brain_scope_for_request(request, session)
    if scope is not None:
        return visible & {scope}
    return visible
