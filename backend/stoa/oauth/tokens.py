from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from stoa.auth.tokens import PREFIX, hash_token
from stoa.models import ApiToken


@dataclass
class TokenPair:
    access_token: str
    refresh_token: str
    expires_in: int
    scope: str


def _raw() -> str:
    return f"{PREFIX}_{secrets.token_urlsafe(32)}"


def issue_token_pair(session: Session, *, owner_id: uuid.UUID, client_id: str, scope: str,
                     resource: str, access_ttl: int, family_id: uuid.UUID | None = None) -> TokenPair:
    """Mint an oauth_access + oauth_refresh ApiToken pair for owner_id, bound to resource.
    The access token expires; the refresh token does not (it rotates).

    family_id ties the whole refresh lineage together (RFC 6819 §5.2.2.3 revoke-on-replay): None (the
    default) starts a NEW family — this is the original grant minted by exchange_authorization_code;
    rotate_refresh_token passes the OLD token's family_id so the new pair INHERITS it. Both rows in
    the pair get stamped so the entire lineage is revocable by family_id in one UPDATE."""
    now = datetime.now(timezone.utc)
    family_id = family_id or uuid.uuid4()
    raw_access, raw_refresh = _raw(), _raw()
    refresh = ApiToken(identity_id=owner_id, token_hash=hash_token(raw_refresh), prefix=PREFIX,
                       last4=raw_refresh[-4:], name=f"oauth:{client_id}", scope=scope,
                       kind="oauth_refresh", client_id=client_id, oauth_resource=resource,
                       family_id=family_id)
    session.add(refresh); session.flush()
    access = ApiToken(identity_id=owner_id, token_hash=hash_token(raw_access), prefix=PREFIX,
                      last4=raw_access[-4:], name=f"oauth:{client_id}", scope=scope,
                      kind="oauth_access", client_id=client_id, oauth_resource=resource,
                      refresh_parent_id=refresh.id, family_id=family_id,
                      expires_at=now + timedelta(seconds=access_ttl))
    session.add(access)
    return TokenPair(access_token=raw_access, refresh_token=raw_refresh, expires_in=access_ttl, scope=scope)


def load_refresh(session: Session, raw_refresh: str, *, client_id: str) -> ApiToken | None:
    row = session.execute(select(ApiToken).where(ApiToken.token_hash == hash_token(raw_refresh))).scalars().first()
    if (row is None or row.kind != "oauth_refresh" or row.revoked_at is not None
            or row.client_id != client_id):
        return None
    return row


def find_revoked_refresh(session: Session, raw_refresh: str, *, client_id: str) -> ApiToken | None:
    """The refresh-token row for this raw token IF it exists, is an oauth_refresh for this client, and
    is ALREADY REVOKED — else None. This is the reuse-detection lookup (RFC 6819 §5.2.2.3): a presented
    refresh that load_refresh rejected as revoked (a replay of a rotated-out token) is found here so the
    provider can revoke the whole family. Pure read — kept separate from load_refresh (which stays the
    'still-valid' path) so the provider stays clean. Garbage/unknown tokens → None (no family action)."""
    row = session.execute(select(ApiToken).where(ApiToken.token_hash == hash_token(raw_refresh))).scalars().first()
    if (row is None or row.kind != "oauth_refresh" or row.client_id != client_id
            or row.revoked_at is None):
        return None
    return row


def revoke_family(session: Session, family_id: uuid.UUID | None) -> None:
    """Revoke EVERY not-yet-revoked token in a refresh family (RFC 6819 §5.2.2.3 revoke-on-replay).
    Idempotent — a no-op if the family is already fully revoked (the `revoked_at IS NULL` guard).
    Guards family_id None (a legacy pre-family token, or a PAT) → no-op, never a table-wide UPDATE."""
    if family_id is None:
        return
    session.execute(
        update(ApiToken)
        .where(ApiToken.family_id == family_id, ApiToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(timezone.utc)))


def rotate_refresh_token(session: Session, *, raw_refresh: str, client_id: str, scope: str,
                         resource: str, access_ttl: int) -> TokenPair:
    old = load_refresh(session, raw_refresh, client_id=client_id)
    if old is None:
        raise ValueError("invalid_grant")
    now = datetime.now(timezone.utc)
    # Revoke the old refresh ATOMICALLY (close the TOCTOU): the conditional UPDATE stamps revoked_at
    # only while it is still NULL, so of two concurrent legit rotations of the SAME token exactly one
    # wins (Postgres row-locks it) — the loser sees rowcount 0. A rowcount-0 loss means the token was
    # already rotated/revoked out from under us → treat it as a REPLAY and kill the whole family
    # (RFC 6819 §5.2.2.3), then invalid_grant (the provider maps ValueError→TokenError).
    won = session.execute(
        update(ApiToken)
        .where(ApiToken.id == old.id, ApiToken.revoked_at.is_(None))
        .values(revoked_at=now)
        .returning(ApiToken.id)).first()
    if won is None:
        revoke_family(session, old.family_id)
        raise ValueError("invalid_grant")
    # We won the revoke; cascade-revoke this refresh's direct access children (existing behavior)...
    for child in session.execute(select(ApiToken).where(ApiToken.refresh_parent_id == old.id)).scalars():
        child.revoked_at = now
    # ...and issue the new pair INTO THE SAME FAMILY so the lineage stays revocable as one unit.
    return issue_token_pair(session, owner_id=old.identity_id, client_id=client_id, scope=scope,
                            resource=resource, access_ttl=access_ttl, family_id=old.family_id)


def revoke_by_raw(session: Session, raw: str) -> None:
    """Revoke a token by its raw value (RFC 7009 SHOULD). Revoking ANY oauth token (access OR refresh)
    kills its WHOLE family — every generation across every rotation, not just the direct access<->refresh
    pair. The old direct-pair cascade left the sibling access children of other generations alive; the
    family revoke is a strict SUPERSET of it (family_id ties the entire lineage, stamped on every row).
    A PAT (kind "pat", family_id None) has no lineage → single-row revoke, never a family-wide UPDATE."""
    row = session.execute(select(ApiToken).where(ApiToken.token_hash == hash_token(raw))).scalars().first()
    if row is None:
        return
    if row.family_id is not None:
        revoke_family(session, row.family_id)   # oauth token → kill the whole lineage (RFC 7009 SHOULD)
        return
    row.revoked_at = datetime.now(timezone.utc)  # a PAT (no family) → single-row revoke
