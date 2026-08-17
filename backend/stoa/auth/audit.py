from __future__ import annotations

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from stoa.models import AuthAuditLog

log = logging.getLogger(__name__)


def record_auth_event(session: Session, *, actor_id: uuid.UUID | None, event: str, detail: str = "") -> None:
    """Append an auth event the IdP can't see (token mint/revoke, consent grant/revoke, grant changes,
    identity link/merge, login). Append-only. detail is a REDACTED descriptor — NEVER a raw token
    (ids / last4 / scope / client_id only). Resilient: an audit-write failure must NEVER break the
    auth action it records — catch + log, don't raise.

    The insert runs inside a SAVEPOINT (begin_nested) so a half-failed flush rolls back JUST this
    audit row without poisoning the outer transaction — the caller's real work (the mint/consent/
    grant it accompanies) still commits (mirrors bootstrap.py / linking.py guarded inserts)."""
    try:
        with session.begin_nested():
            session.add(AuthAuditLog(actor_id=actor_id, event=event[:60], detail=(detail or "")[:1000]))
    except Exception:
        # Audit is best-effort accountability, not a gate: never let a logging failure fail the login/
        # token/consent operation it accompanies. The SAVEPOINT above has already rolled back the
        # audit insert, leaving the outer transaction clean. Log loudly so a real DB issue is visible.
        log.exception("auth audit write failed for event=%s (non-fatal)", event)


def list_auth_events(session: Session, *, actor_id: uuid.UUID) -> list[AuthAuditLog]:
    """This actor's audit events, newest first. Used by tests today; the owner-facing surfacing of
    this log (activity panel) is a separate future item — this is the capture, not the display."""
    return list(session.execute(select(AuthAuditLog).where(
        AuthAuditLog.actor_id == actor_id).order_by(AuthAuditLog.created_at.desc())).scalars())
