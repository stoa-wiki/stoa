from __future__ import annotations

import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from stoa.auth.tokens import hash_token
from stoa.models import OAuthAuthorizationCode, OAuthClient, OAuthConsent


# --- clients ---
def save_client(session: Session, *, client_id: str, client_secret: str | None, redirect_uris: list[str],
                token_endpoint_auth_method: str, grant_types: list[str], response_types: list[str],
                scope: str, client_name: str, owner_id: uuid.UUID | None,
                client_uri: str = "", logo_uri: str = "",
                client_id_issued_at: int | None = None,
                client_secret_expires_at: int | None = None) -> OAuthClient:
    row = OAuthClient(
        client_id=client_id,
        client_secret_hash=(hash_token(client_secret) if client_secret else None),
        redirect_uris=list(redirect_uris), token_endpoint_auth_method=token_endpoint_auth_method,
        grant_types=list(grant_types), response_types=list(response_types), scope=scope or "",
        client_name=client_name or "", client_uri=client_uri or "", logo_uri=logo_uri or "",
        owner_id=owner_id, client_id_issued_at=client_id_issued_at,
        client_secret_expires_at=client_secret_expires_at)
    session.add(row)
    return row


def load_client(session: Session, client_id: str) -> OAuthClient | None:
    row = session.get(OAuthClient, client_id)
    return None if (row is None or row.disabled_at is not None) else row


def verify_client_secret(client: OAuthClient, secret: str) -> bool:
    if not client.client_secret_hash:
        return False
    return hmac.compare_digest(client.client_secret_hash, hash_token(secret))


def disable_client(session: Session, client_id: str) -> None:
    row = session.get(OAuthClient, client_id)
    if row is not None:
        row.disabled_at = datetime.now(timezone.utc)


# --- authorization codes ---
def save_auth_code(session: Session, *, client_id: str, owner_id: uuid.UUID | None, redirect_uri: str,
                   scope: str, resource: str | None, code_challenge: str, ttl_seconds: int) -> str:
    """Create a code; return the RAW code (stored only as a hash). >=160 bits of entropy."""
    raw = secrets.token_urlsafe(32)
    session.add(OAuthAuthorizationCode(
        code_hash=hash_token(raw), client_id=client_id, owner_id=owner_id, redirect_uri=redirect_uri,
        scope=scope or "", resource=resource, code_challenge=code_challenge, code_challenge_method="S256",
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)))
    return raw


def consume_auth_code(session: Session, raw: str, *, client_id: str) -> OAuthAuthorizationCode | None:
    """Load + mark consumed (single-use). Returns None if unknown / wrong client / expired / already used.

    Single-use is ATOMIC at the DB: a conditional UPDATE stamps consumed_at ONLY
    while it is still NULL (and the code matches this client + hasn't expired), returning the row on
    success. This is a compare-and-swap — Postgres row-locks the matching row, so two concurrent
    /token requests racing the SAME code can NEVER both win (exactly one UPDATE affects a row; the
    other sees rowcount 0 and gets None). A read-then-write would let both pass a Python `consumed_at
    is None` check before either flushed → two token pairs from one code (safe only on a single
    worker; broken on scale-out). Mirrors the claim_job() CAS idiom (ingest/runner.py)."""
    now = datetime.now(timezone.utc)
    won = session.execute(
        update(OAuthAuthorizationCode)
        .where(OAuthAuthorizationCode.code_hash == hash_token(raw),
               OAuthAuthorizationCode.consumed_at.is_(None),
               OAuthAuthorizationCode.client_id == client_id,
               OAuthAuthorizationCode.expires_at >= now)
        .values(consumed_at=now)
        .returning(OAuthAuthorizationCode.code_hash)).first()
    if won is None:
        # No row matched the guard → unknown / wrong client / expired / already consumed. All → None
        # (preserves the prior behavior; a wrong-client or expired attempt never burns a live code).
        return None
    # The UPDATE synchronized the identity map, so this re-fetch sees the now-consumed row.
    return session.get(OAuthAuthorizationCode, hash_token(raw))


# --- consents ---
def active_consent(session: Session, *, owner_id: uuid.UUID, client_id: str) -> OAuthConsent | None:
    row = session.execute(select(OAuthConsent).where(
        OAuthConsent.owner_id == owner_id, OAuthConsent.client_id == client_id)).scalars().first()
    return row if (row is not None and row.revoked_at is None) else None


def grant_consent(session: Session, *, owner_id: uuid.UUID, client_id: str, scope: str) -> OAuthConsent:
    existing = session.execute(select(OAuthConsent).where(
        OAuthConsent.owner_id == owner_id, OAuthConsent.client_id == client_id)).scalars().first()
    if existing is not None:
        existing.revoked_at = None
        existing.scope = scope
        existing.granted_at = func.now()
        return existing
    row = OAuthConsent(owner_id=owner_id, client_id=client_id, scope=scope)
    session.add(row)
    return row


def revoke_consent(session: Session, *, owner_id: uuid.UUID, client_id: str) -> None:
    row = active_consent(session, owner_id=owner_id, client_id=client_id)
    if row is not None:
        row.revoked_at = datetime.now(timezone.utc)


def list_consents(session: Session, *, owner_id: uuid.UUID) -> list[OAuthConsent]:
    return list(session.execute(select(OAuthConsent).where(
        OAuthConsent.owner_id == owner_id, OAuthConsent.revoked_at.is_(None))).scalars())
