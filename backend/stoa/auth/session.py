from __future__ import annotations

import secrets
import time
from dataclasses import dataclass

from stoa.auth.identity import Identity

COOKIE_NAME = "__Host-stoa_session"


@dataclass
class _Entry:
    subject: str
    email: str
    display_name: str
    created_at: float
    last_seen: float
    csrf: str


class SessionStore:
    """Opaque server-side sessions (revocable — unlike a self-contained JWT). In-process dict for
    single-instance self-host; the interface (create/lookup/revoke) is the seam for a shared
    store (Redis/DB). Enforces idle + absolute timeouts server-side."""

    def __init__(self, idle_seconds: int, absolute_seconds: int) -> None:
        self._idle = idle_seconds
        self._absolute = absolute_seconds
        self._sessions: dict[str, _Entry] = {}

    def create(self, subject: str, email: str, display_name: str = "") -> str:
        sid = secrets.token_urlsafe(32)
        now = time.time()
        self._sessions[sid] = _Entry(subject, email, display_name, now, now, secrets.token_urlsafe(16))
        return sid

    def lookup(self, sid: str | None) -> Identity | None:
        if not sid:
            return None
        e = self._sessions.get(sid)
        if e is None:
            return None
        now = time.time()
        if now - e.last_seen > self._idle or now - e.created_at > self._absolute:
            self._sessions.pop(sid, None)
            return None
        e.last_seen = now
        return Identity(subject=e.subject, email=e.email, display_name=e.display_name, source="oidc")

    def csrf_for(self, sid: str | None) -> str | None:
        e = self._sessions.get(sid) if sid else None
        return e.csrf if e else None

    def revoke(self, sid: str) -> None:
        self._sessions.pop(sid, None)
