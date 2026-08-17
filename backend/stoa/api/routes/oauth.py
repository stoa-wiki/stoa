"""The in-app OAuth 2.1 consent flow.

stoa's AS uses a BROKER pattern: the SDK's /authorize handler does NOT mint a code — the provider
(StoaOAuthProvider.authorize) stashes the pending request and redirects the browser to
/oauth/consent/{rid} here. This router is where the LOGGED-IN resource owner sees what the client is
asking for and approves (mint a code) or denies (bounce back with error=access_denied). It also hosts
the "Connected Apps" management surface: list the caller's active consents, and disconnect one —
which revokes the consent AND cascade-revokes the CALLER'S OWN tokens for that client (RFC 7009
client-ownership: an app you disconnect must lose its access, but ONLY your grant to it — never
another user's tokens for the same client).

Every route requires a logged-in identity (current_identity) and the writes carry csrf_protect — the
consent decision + the disconnect are cookie-authed browser POSTs/DELETEs, exactly the class the CSRF
guard defends. The router is ALSO mounted with the standard protected-router guard in create_app
(defense in depth); the per-route deps here make the requirement explicit + independently testable."""

from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, status
from mcp.server.auth.provider import construct_redirect_uri
from pydantic import BaseModel
from sqlalchemy import update

from stoa.api.deps import get_session, get_settings_dep
from stoa.auth.audit import record_auth_event
from stoa.auth.csrf import csrf_protect
from stoa.auth.deps import current_identity
from stoa.auth.identity import Identity
from stoa.config import Settings
from stoa.models import ApiToken, OAuthClient
from stoa.oauth import store
from stoa.oauth.consent import PendingAuth
from stoa.repository_auth import get_identity_by_subject

router = APIRouter(prefix="/oauth")

_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _scope_human(scope: str) -> str:
    """A one-line, plain-language summary of what the client is asking for. Write implies read, so
    'write' anywhere in the space-separated scope means the fuller message."""
    return "Read your brains and add to them" if "write" in scope.split() else "Read your brains"


def _pending_or_404(request: Request, rid: str, *, pop: bool) -> PendingAuth:
    """Read (or single-use POP) the pending-auth from the provider stash. 404 when the AS isn't
    enabled (no provider) or the rid is unknown/expired — an opaque, expiring server-side record, so
    a stale/guessed rid simply looks 'expired' (no oracle)."""
    provider = getattr(request.app.state, "oauth_provider", None)
    if provider is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="oauth not enabled")
    pa = provider.stash.pop(rid) if pop else provider.stash.get(rid)
    if pa is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="consent request expired")
    return pa


@router.get("/consent/{rid}")
def consent_details(rid: str, request: Request,
                    _ident: Identity = Depends(current_identity)) -> dict:
    """What the client is asking for, for the consent screen. Login-gated (current_identity) — a
    non-logged-in browser 401s and the SPA bounces to login first."""
    pa = _pending_or_404(request, rid, pop=False)
    host = urlsplit(pa.redirect_uri).hostname or pa.redirect_uri
    return {
        "client_name": pa.client_name,
        "scope": pa.scope,
        "scope_human": _scope_human(pa.scope),
        "redirect_host": host,
        "loopback": host in _LOOPBACK_HOSTS,
    }


class ConsentDecision(BaseModel):
    approve: bool


@router.post("/consent/{rid}", dependencies=[Depends(csrf_protect)])
def consent_decide(rid: str, body: ConsentDecision, request: Request,
                   ident: Identity = Depends(current_identity),
                   settings: Settings = Depends(get_settings_dep),
                   session=Depends(get_session)) -> dict:
    """Approve (mint a code + record consent) or deny (bounce back with error=access_denied) the
    pending request. Single-use: pop() atomically removes the pending-auth, so only one POST can ever
    mint a code (Fix #1's single-winner gate). On approve the rid is popped only AFTER the identity is
    validated, so a transient failure (identity not yet persisted → 400) leaves the rid retryable
    rather than burned. Returns the client-callback URL for the SPA to navigate to."""
    # Peek first (do NOT burn the rid): 404 on no-provider / unknown / expired.
    pa = _pending_or_404(request, rid, pop=False)
    if not body.approve:
        # Deny is terminal — pop to clean up the stash entry, then bounce back with access_denied.
        request.app.state.oauth_provider.stash.pop(rid)
        return {"redirect_to": construct_redirect_uri(
            pa.redirect_uri, error="access_denied", state=pa.state)}

    # Approve: resolve the logged-in identity's persisted row (owner_id everything hangs off) BEFORE
    # burning the rid, so a transient 400 leaves it retryable.
    row = get_identity_by_subject(session, ident.subject)
    if row is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="identity not persisted")
    # Commit point: atomically pop the rid (the single-winner gate). A concurrent POST that already
    # won it gets the entry; we then get None → 404 (the code was minted exactly once by the winner).
    pa = request.app.state.oauth_provider.stash.pop(rid)
    if pa is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="consent request expired")
    store.grant_consent(session, owner_id=row.id, client_id=pa.client_id, scope=pa.scope)
    code = store.save_auth_code(
        session, client_id=pa.client_id, owner_id=row.id, redirect_uri=pa.redirect_uri,
        scope=pa.scope, resource=pa.resource, code_challenge=pa.code_challenge,
        ttl_seconds=settings.oauth_code_ttl)
    session.flush()
    record_auth_event(session, actor_id=row.id, event="oauth.consent.grant",
                      detail=f"client={pa.client_id} scope={pa.scope}")
    return {"redirect_to": construct_redirect_uri(pa.redirect_uri, code=code, state=pa.state)}


@router.get("/connected-apps")
def connected_apps(ident: Identity = Depends(current_identity), session=Depends(get_session)) -> list[dict]:
    """The caller's active (non-revoked) consents — the 'Connected Apps' list. client_name is looked
    up from the registered client (falls back to the client_id if the client row is gone)."""
    row = get_identity_by_subject(session, ident.subject)
    if row is None:
        return []
    out: list[dict] = []
    for c in store.list_consents(session, owner_id=row.id):
        client = session.get(OAuthClient, c.client_id)
        out.append({
            "client_id": c.client_id,
            "client_name": (client.client_name if client and client.client_name else c.client_id),
            "scope": c.scope,
            "granted_at": c.granted_at.isoformat(),
        })
    return out


@router.delete("/connected-apps/{client_id}", dependencies=[Depends(csrf_protect)])
def disconnect_app(client_id: str, ident: Identity = Depends(current_identity),
                   session=Depends(get_session)) -> dict:
    """Disconnect a client: revoke the caller's consent AND cascade-revoke the caller's own tokens
    for that client (RFC 7009 — disconnecting an app must actually kill its access). PINNED
    client-ownership invariant: the token revoke is filtered on identity_id == the CALLER's row id,
    so it can NEVER touch another user's tokens even for the same client_id."""
    row = get_identity_by_subject(session, ident.subject)
    if row is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="identity not persisted")
    store.revoke_consent(session, owner_id=row.id, client_id=client_id)
    # Cascade-revoke ONLY this owner's live tokens for this client (identity_id filter is the
    # ownership fence — never widen it to client_id alone).
    session.execute(
        update(ApiToken)
        .where(ApiToken.identity_id == row.id, ApiToken.client_id == client_id,
               ApiToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(timezone.utc)))
    session.flush()
    record_auth_event(session, actor_id=row.id, event="oauth.consent.revoke",
                      detail=f"client={client_id}")
    return {"ok": True}
