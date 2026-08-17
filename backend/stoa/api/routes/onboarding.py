"""Onboarding-state endpoint — the server-side "first-run walkthrough finished" flag.

Stored server-side (NOT localStorage) so it survives a cache clear / incognito / new browser / new
device — the industry standard for in-app onboarding behind a login (Notion/Linear/GitHub/Slack).
Two homes, one contract (both models already exist — no new table):
  - auth OFF (none-mode)  → InstanceSettings.onboarding_completed  (one user per instance).
  - auth ON  (oidc/proxy) → the caller's Identity.onboarding_completed (follows the person).
localStorage on the SPA is only an optimistic cache to avoid a flash before this loads — never the
source of truth. Read requires any authenticated caller (current_identity → 401 in a non-none mode
with no credential); the write is the caller marking their OWN state (never another user's).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from stoa.api.deps import get_session
from stoa.auth.deps import current_identity
from stoa.auth.identity import Identity
from stoa.repository_auth import get_identity_by_subject
from stoa.settings_store import get_settings_row

router = APIRouter()


class OnboardingState(BaseModel):
    completed: bool


@router.get("/onboarding", response_model=OnboardingState)
def get_onboarding(session: Session = Depends(get_session),
                   ident: Identity = Depends(current_identity)) -> OnboardingState:
    """Has this user finished the first-run walkthrough? Resolved from the per-person Identity flag
    when auth is on, else the per-instance InstanceSettings flag (none-mode)."""
    return OnboardingState(completed=_read(session, ident))


@router.post("/onboarding", response_model=OnboardingState)
def set_onboarding(body: OnboardingState, session: Session = Depends(get_session),
                   ident: Identity = Depends(current_identity)) -> OnboardingState:
    """Persist the caller's own onboarding-complete state (idempotent — safe to POST True repeatedly;
    False resets so 'take the tour again' from a fresh session is possible)."""
    _write(session, ident, body.completed)
    session.flush()
    return OnboardingState(completed=body.completed)


def _read(session: Session, ident: Identity) -> bool:
    if ident.source == "none":
        return bool(get_settings_row(session).onboarding_completed)
    row = get_identity_by_subject(session, ident.subject)
    if row is None:
        # A non-none caller with no persisted row shouldn't happen (current_identity persists it),
        # but never 500 the read — treat as not-yet-onboarded (safe: worst case re-shows the tour).
        return False
    return bool(row.onboarding_completed)


def _write(session: Session, ident: Identity, completed: bool) -> None:
    if ident.source == "none":
        get_settings_row(session).onboarding_completed = completed
        return
    row = get_identity_by_subject(session, ident.subject)
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Identity could not be resolved.",
                            headers={"WWW-Authenticate": "Bearer"})
    row.onboarding_completed = completed
