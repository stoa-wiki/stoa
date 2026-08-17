import logging
import uuid as _uuid
from datetime import datetime, timedelta, timezone

from authlib.integrations.starlette_client import OAuthError
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from stoa.api.deps import get_session, get_settings_dep
from stoa.auth.audit import record_auth_event
from stoa.auth.csrf import _public_origin, csrf_protect
from stoa.auth.deps import current_identity, require_brain, require_brain_owner
from stoa.auth.identity import Identity, canonical_email
from stoa.auth.linking import resolve_or_link
from stoa.auth.logout import build_idp_logout_url
from stoa.auth.oidc import build_oauth, secure_id_token_options
from stoa.auth.provider_policy import build_policies
from stoa.auth.providers_registry import provider_names
from stoa.auth.ratelimit import rate_limit
from stoa.auth.redirect import safe_next
from stoa.auth.session import COOKIE_NAME
from stoa.auth.tokens import mint_token, token_for_request
from stoa.config import Settings
from stoa.models import ApiToken
from stoa.repository_auth import (
    add_grant,
    add_group_grant,
    get_identity_by_email,
    get_identity_by_subject,
    grant_role,
    list_grants,
    list_group_grants,
    remove_grant,
    remove_group_grant,
    set_identity_groups,
    visible_brain_ids,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/auth")

# Privilege RANK for the mint-amplification gate: a bearer caller can only mint a token whose
# scope is EQUAL-OR-WEAKER than the one it presents. A rank (not a hardcoded read→write pair) so a
# future scope can't slip past a two-value comparison — a higher rank means broader authority.
_SCOPE_RANK = {"read": 0, "write": 1}

# Realistic upper bound on a token's lifetime (10 years). Bounds expires_in_days so an enormous int
# can't OverflowError inside timedelta(days=...) → a raw 500; over the ceiling is a clean 422.
_MAX_EXPIRES_IN_DAYS = 3650


@router.get("/config")
def auth_config(settings: Settings = Depends(get_settings_dep)) -> dict:
    """Public capability endpoint: booleans/mode ONLY, never secrets. The SPA reads this to decide
    whether to render the auth/sharing UI.

    `group_sharing` is TRUE iff auth is in oidc mode AND at least one CONFIGURED provider declares a
    groups claim (STOA_AUTH_OIDC_<SLUG>_GROUPS_CLAIM). Group CAPTURE is opt-in server-side (a policy's
    groups_claim defaults to None — see provider_policy), so this mirrors it in the UI: a self-hoster
    with auth on but no groups configured never sees a confusing group-sharing control. It is a
    deployment CAPABILITY (config-derived), not a secret. Computed from the real config each request
    (env reads only, no I/O) and FAIL-SAFE to False on any misconfig — never 500 the config endpoint."""
    group_sharing = False
    if settings.auth_mode == "oidc":
        try:
            policies = build_policies(provider_names(settings))
            group_sharing = any(p.groups_claim for p in policies.values())
        except Exception:  # a provider misconfig must never 500 the public config endpoint
            group_sharing = False
    return {"auth_enabled": settings.auth_mode != "none", "mode": settings.auth_mode,
            "group_sharing": group_sharing}


@router.get("/me")
def me(ident: Identity = Depends(current_identity)) -> dict:
    return {"subject": ident.subject, "email": ident.email,
            "display_name": ident.display_name, "is_owner": ident.is_owner, "source": ident.source}


@router.get("/csrf")
def csrf(request: Request, settings: Settings = Depends(get_settings_dep)) -> dict:
    """Hand the SPA the synchronizer token for its current cookie session, so it can echo
    it in the X-CSRF-Token header on state-changing requests (validated server-side by csrf_protect).
    In none-mode there is no session and CSRF is a no-op, so return an empty token — the SPA tolerates
    that and sends nothing (the backend no-ops CSRF anyway). With auth on but no session cookie → 401,
    so the SPA is bounced to login rather than silently getting an un-usable empty token."""
    if settings.auth_mode == "none":
        return {"csrf": ""}
    sid = request.cookies.get(COOKIE_NAME)
    tok = request.app.state.session_store.csrf_for(sid) if sid else None
    if not tok:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated",
                            headers={"WWW-Authenticate": "Bearer"})
    return {"csrf": tok}


@router.get("/login", dependencies=[Depends(rate_limit("login"))])
async def login(request: Request, next: str = "", provider: str = "",
                settings=Depends(get_settings_dep)):
    if settings.auth_mode != "oidc":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    # Select the login provider by slug (multi-provider). A blank provider → the default (first
    # configured, or the legacy stoa_idp). An UNKNOWN provider → 404 (never a 500 / silent fallback):
    # the caller asked for a login path that doesn't exist.
    names = provider_names(settings)
    chosen = provider or names[0]
    if chosen not in names:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    # Stash the validated return-to AND the chosen provider in the signed authlib session (same store
    # as the OAuth state — server-side, never sent to the IdP). `next` is validated again at use in
    # callback (defense in depth). The provider is stashed so the callback exchanges the code with the
    # SAME client that started the flow.
    request.session["next"] = safe_next(next)
    request.session["provider"] = chosen
    oauth = build_oauth(settings)
    client = oauth.create_client(chosen)
    return await client.authorize_redirect(request, settings.auth_oidc_redirect_url)


@router.get("/callback")
async def callback(request: Request, settings=Depends(get_settings_dep),
                   session=Depends(get_session)):
    if settings.auth_mode != "oidc":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    oauth = build_oauth(settings)
    names = provider_names(settings)
    # The provider that STARTED this flow (stashed at /login). Fall back to the default if absent
    # (a bare/legacy callback), and never trust a stashed value that is no longer a configured slug.
    provider = request.session.get("provider") or names[0]
    if provider not in names:
        provider = names[0]
    client = oauth.create_client(provider)
    # Per-connection claim policy for the CHOSEN provider. `apply` maps THIS connection's real claim
    # NAMES onto stoa's four claims, canonicalizes the email, and applies the default-OFF, boot-gated
    # trust-email coercion — BEFORE resolve_or_link keys on them. A DEFAULT provider (standard claim
    # names, trust-email off) yields exactly identity_from_userinfo's (subject, email, email_verified),
    # so this is ADDITIVE and the default path is unchanged; the legacy empty-providers slug `stoa_idp`
    # gets the default policy, which is correct. `provider` is already clamped into `names`, and
    # build_policies builds one policy per slug in `names`, so policies[provider] never KeyErrors for a
    # validly-configured connection. Built here (env reads, no I/O) so per-slug overrides stay
    # consistent with providers_registry.
    policies = build_policies(names)
    try:
        # Defense-in-depth id_token hardening (red-team C): pin the accepted signing algs to
        # asymmetric-only (strip a hostile discovery doc's `none`/HS*) AND enforce audience membership
        # directly (not only via authlib's azp) + preserve issuer validation. Request-time / cached
        # metadata — never a boot fetch. See stoa.auth.oidc.secure_id_token_options.
        claims_options = await secure_id_token_options(client)
        token = await client.authorize_access_token(request, claims_options=claims_options or None)
        # policy.apply raises KeyError if the configured subject claim is absent — caught below and
        # surfaced as login_failed (never a 500), exactly like a malformed userinfo.
        nc = policies[provider].apply(token["userinfo"])
    except OAuthError as exc:
        log.warning("OIDC callback rejected: %s", exc)
        return RedirectResponse(url="/?auth_error=login_failed", status_code=status.HTTP_303_SEE_OTHER)
    except Exception:  # token fetch / network / malformed userinfo / missing subject claim — no stack leak
        log.exception("OIDC callback failed unexpectedly")
        return RedirectResponse(url="/?auth_error=login_failed", status_code=status.HTTP_303_SEE_OTHER)
    # nc.groups is COMPUTED here (normalized list[str], mapped from this connection's groups claim).
    # Pass THIS connection's trust-email flag so resolve_or_link can fail-closed-gate its verified-email
    # cross-link: a trust-email connection's email_verified is operator-coerced, so it must never
    # auto-link into an identity a DIFFERENT provider verified (red-team cross-provider takeover).
    row = resolve_or_link(session, provider=provider, subject=nc.subject, email=nc.email,
                          email_verified=nc.email_verified, display_name=nc.name,
                          trust_email=policies[provider].trust_email, settings=settings)
    session.flush()
    # C3: snapshot the caller's group membership onto their identity row + stamp now(), but ONLY when
    # this connection actually CONFIGURES a groups claim (opt-in, default-OFF). With no groups claim
    # there is NO write, NO stamp, and NO group query — strictly byte-identical to pre-group-sharing.
    #
    # This interactive OIDC login callback is the ONLY place groups are (re-)stamped. It is NOT reached
    # per OAuth-client authorization or per PAT request — those surfaces READ the snapshot back from the
    # identity row every request (freshness-gated at resolution), they do not re-stamp it. So a group
    # snapshot only refreshes when the human logs in interactively again; between logins every surface
    # (web session, PAT, OAuth client) sees the same row-stored, freshness-bounded groups. Groups NEVER
    # touch is_owner / tenant_id (they live only in the BrainGrant plane).
    if policies[provider].groups_claim:
        set_identity_groups(session, row.id, nc.groups)
        session.flush()
    record_auth_event(session, actor_id=row.id, event="auth.login", detail=f"provider={provider}")
    sid = request.app.state.session_store.create(subject=row.subject, email=row.email,
                                                  display_name=row.display_name)
    request.session.pop("provider", None)                 # single-use; don't leak into the next flow
    dest = safe_next(request.session.pop("next", None))   # single-use; re-validated at use
    resp = RedirectResponse(url=dest)
    resp.set_cookie(COOKIE_NAME, sid, httponly=True, secure=True, samesite="lax", path="/")
    return resp


@router.post("/logout", dependencies=[Depends(csrf_protect)])
async def logout(request: Request, settings=Depends(get_settings_dep)):
    sid = request.cookies.get(COOKIE_NAME)
    if sid:
        request.app.state.session_store.revoke(sid)   # end the stoa session (unchanged)
    # RP-initiated logout: also end the IdP (Cognito) session, else the IdP silently re-auths on the
    # next visit and the user never sees a login screen. Return the IdP logout URL as JSON so the SPA
    # performs the top-level navigation (a fetch can't follow a cross-origin redirect to nav the page).
    logout_url = ""
    if settings.auth_mode == "oidc":
        metadata = None
        try:
            metadata = await build_oauth(settings).stoa_idp.load_server_metadata()  # cached from login
        except Exception:
            metadata = None      # metadata fetch failure must NOT break logout → local fallback
        logout_url = build_idp_logout_url(
            metadata=metadata, client_id=settings.auth_oidc_client_id,
            public_origin=_public_origin(settings),
            cognito_logout_url=settings.auth_oidc_logout_url) or ""
    resp = JSONResponse({"logout_url": logout_url})
    # Mirror the SET attributes (secure/httponly/samesite) so the deletion Set-Cookie satisfies the
    # __Host- prefix contract and reliably clears on strict browsers — a delete-cookie whose flags
    # don't match the __Host- rules can be ignored, leaving a stale (already server-revoked) cookie.
    resp.delete_cookie(COOKIE_NAME, path="/", secure=True, httponly=True, samesite="lax")
    return resp


class GrantIn(BaseModel):
    email: str
    role: str = "read"


@router.get("/brains/{brain_id}/grants")
def get_grants(brain_id: str = Depends(require_brain("write")), session=Depends(get_session)) -> list[dict]:
    # Join the identity so the UI can show a human-readable tag (name/email) instead of a raw UUID.
    # display_name/email default "" on the Identity model (a pending invite has neither yet), so the
    # SPA falls back name → email → short-uuid. No secret is exposed — the caller already holds write
    # on this brain (require_brain("write")), so seeing its collaborators is within their authority.
    from stoa.models import Identity as IdentityRow
    out: list[dict] = []
    for g in list_grants(session, brain_id):
        ir = session.get(IdentityRow, g.identity_id)
        out.append({"identity_id": str(g.identity_id), "role": g.role,
                    "display_name": (ir.display_name if ir else ""),
                    "email": (ir.email if ir else "")})
    return out


@router.post("/brains/{brain_id}/grants", dependencies=[Depends(csrf_protect)])
def post_grant(body: GrantIn, brain_id: str = Depends(require_brain("write")),
               ident: Identity = Depends(current_identity),
               session=Depends(get_session)) -> dict:
    if body.role not in ("read", "write"):
        raise HTTPException(status_code=422, detail="role must be read or write")
    from stoa.models import Identity as IdentityRow
    # Canonicalize the invitee email to the stable case-folded key so the invite we store lines
    # up with the same-canonicalized email an OIDC login later asserts — a mixed-case invite can't
    # strand. The SAME key feeds the existing-identity lookup, the invite subject, and the audit line.
    email = canonical_email(body.email)
    # Grant to the existing identity with this email; if none has logged in yet, pre-provision a
    # PENDING invite identity (subject "invite|<email>"). NOTE: linking a
    # pending invite row to the real identity on first OIDC login (by email match) is deferred — for
    # self-host, granting to an already-known teammate is the primary path and now works.
    target = get_identity_by_email(session, email)
    if target is None:
        target = IdentityRow(subject=f"invite|{email}", email=email)
        session.add(target); session.flush()
    add_grant(session, brain_id, target.id, body.role); session.flush()
    actor = get_identity_by_subject(session, ident.subject)
    record_auth_event(session, actor_id=(actor.id if actor else None), event="grant.added",
                      detail=f"brain={brain_id} email={email} role={body.role}")
    return {"ok": True}


@router.delete("/brains/{brain_id}/grants/{identity_id}", dependencies=[Depends(csrf_protect)])
def delete_grant(identity_id: str, brain_id: str = Depends(require_brain("write")),
                 ident: Identity = Depends(current_identity),
                 session=Depends(get_session)) -> dict:
    target_id = _uuid.UUID(identity_id)
    remove_grant(session, brain_id, target_id); session.flush()
    # Cascade: losing access to a brain disables the tokens that reached it (access-based model —
    # "a token becomes inactive if the user loses access to the resource"). Revoke ONLY that
    # identity's live tokens scoped to THIS brain; unscoped ("all my brains") and other-brain tokens
    # are untouched. Mirrors the OAuth consent-revoke cascade (bounded UPDATE, identity_id fence).
    revoked = session.execute(
        update(ApiToken)
        .where(ApiToken.identity_id == target_id, ApiToken.brain_scope == brain_id,
               ApiToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(timezone.utc)))
    session.flush()
    actor = get_identity_by_subject(session, ident.subject)
    record_auth_event(session, actor_id=(actor.id if actor else None), event="grant.removed",
                      detail=f"brain={brain_id} identity={identity_id}")
    if revoked.rowcount:
        record_auth_event(session, actor_id=(actor.id if actor else None),
                          event="token.revoked_via_grant_removal",
                          detail=f"brain={brain_id} identity={identity_id} count={revoked.rowcount}")
    return {"ok": True}


# ── C3: group-based sharing (share a brain with an IdP/OIDC GROUP NAME) ────────────────────────────
# LISTING (GET) mirrors the individual-grant read: require_brain("write") (a write-collaborator may see
# the group collaborators). MUTATION (POST/DELETE) is OWNER-ONLY (require_brain_owner) — TIGHTER than
# individual grants: a group grant amplifies blast radius (a write-grantee could re-share the brain to a
# whole IdP group, transitively, on the OWNER's keys), so only the brain owner may add/remove one. A
# group grant is enforced LIVE at request time (authorize_brain / visible_brain_ids re-check group
# membership every request), so removing a grant cuts off access on the next request — no per-token
# cascade is needed (unlike individual grants, a group has many members and no clean token mapping).
_GROUP_GRANT_OWNER_ONLY = "Only the brain's owner can manage group grants for this brain."


class GroupGrantIn(BaseModel):
    # min_length/max_length bound to the BrainGroupGrant.group_name column (String(255)) so an empty or
    # over-length name is a clean 422 at the request boundary — never a raw 500 from a psycopg
    # StringDataRightTruncation on flush (mirrors the TokenIn.name max_length guard).
    group_name: str = Field(..., min_length=1, max_length=255)
    role: str = "read"


def _brain_owner_tenant(session, brain_id):
    """The brain owner's home tenant, stamped EXPLICITLY onto a group grant (add) and used as the
    tenant-scope of a group-grant delete, so both land on / target the managed tenant wall (the managed
    before_flush stamper skips Tier-2 tables). NULL for a NULL-owner (none-mode local) brain or an owner
    with no tenant (OSS single-tenant) → byte-identical.

    MANAGED-EDITION reconciliation NOTE (handled in the managed edition, not an OSS change): this stamp derives
    the tenant from the brain-OWNER chain (brain.owner_id → identities.tenant_id), which is correct for
    OSS (NULL) and for current managed data (a brain is owned, and its owner's tenant is the arm-tenant).
    A latent divergence exists ONLY if managed ever stamps brains.tenant_id on an OWNERLESS brain: the
    group-grant stamp-tenant here must equal the partition builder's arm-tenant
    (derive_tenant_for_job) or a group grant could land on the wrong side of the wall. The managed layer
    must keep those two tenant derivations in lockstep."""
    from stoa.models import Brain as _Brain
    from stoa.models import Identity as _IdentityRow
    brain = session.get(_Brain, brain_id)
    if brain is None or brain.owner_id is None:
        return None
    owner = session.get(_IdentityRow, brain.owner_id)
    return owner.tenant_id if owner is not None else None


@router.get("/brains/{brain_id}/group-grants")
def get_group_grants(brain_id: str = Depends(require_brain("write")),
                     session=Depends(get_session)) -> list[dict]:
    # The caller already holds write on this brain (require_brain("write")), so seeing its group
    # collaborators is within their authority. No secret is exposed (a group name + role only).
    return [{"group_name": g.group_name, "role": g.role} for g in list_group_grants(session, brain_id)]


@router.post("/brains/{brain_id}/group-grants", dependencies=[Depends(csrf_protect)])
def post_group_grant(body: GroupGrantIn,
                     brain_id: str = Depends(require_brain_owner("write",
                                                                 detail=_GROUP_GRANT_OWNER_ONLY)),
                     ident: Identity = Depends(current_identity),
                     session=Depends(get_session)) -> dict:
    if body.role not in ("read", "write"):
        raise HTTPException(status_code=422, detail="role must be read or write")
    # min_length=1 rejects an empty name at the boundary; a whitespace-only name survives that (len>0)
    # but strips to "" here → still a clean 422 rather than storing a blank group.
    group_name = body.group_name.strip()
    if not group_name:
        raise HTTPException(status_code=422, detail="group_name is required")
    # Stamp the brain owner's tenant EXPLICITLY (NULL on OSS) so the grant lands on the tenant wall.
    tenant_id = _brain_owner_tenant(session, brain_id)
    add_group_grant(session, brain_id, group_name, body.role, tenant_id)
    session.flush()
    actor = get_identity_by_subject(session, ident.subject)
    record_auth_event(session, actor_id=(actor.id if actor else None), event="group_grant.added",
                      detail=f"brain={brain_id} group={group_name} role={body.role}")
    return {"ok": True}


@router.delete("/brains/{brain_id}/group-grants/{group_name}", dependencies=[Depends(csrf_protect)])
def delete_group_grant(group_name: str,
                       brain_id: str = Depends(require_brain_owner("write",
                                                                   detail=_GROUP_GRANT_OWNER_ONLY)),
                       ident: Identity = Depends(current_identity),
                       session=Depends(get_session)) -> dict:
    # group_name arrives URL-decoded by Starlette. (A group name containing a literal '/' is an
    # edge case a plain path segment can't carry — vanishingly rare for IdP group labels; a follow-up
    # can move to a body/query param if a real deployment needs it.)
    # Pass the brain owner's tenant (NULL on OSS) so the delete is tenant-scoped (defense-in-depth —
    # see remove_group_grant); byte-identical on OSS where the tenant is NULL.
    remove_group_grant(session, brain_id, group_name, _brain_owner_tenant(session, brain_id))
    session.flush()
    actor = get_identity_by_subject(session, ident.subject)
    record_auth_event(session, actor_id=(actor.id if actor else None), event="group_grant.removed",
                      detail=f"brain={brain_id} group={group_name}")
    return {"ok": True}


class TokenIn(BaseModel):
    # max_length mirrors the ApiToken.name DB column (String(120)) so an over-length name is rejected
    # at the request boundary with a clean 422 instead of flushing → psycopg DataError → 500.
    name: str = Field("", max_length=120)
    scope: str = "read"
    brain_scope: str | None = None
    expires_in_days: int | None = None  # None = never expires; else time-bound the token


class TokenPatchIn(BaseModel):
    name: str = Field(..., max_length=120)  # bound to the DB column width → 422 not 500


@router.post("/tokens", status_code=status.HTTP_201_CREATED, dependencies=[Depends(csrf_protect)])
def create_token(body: TokenIn, request: Request, ident: Identity = Depends(current_identity),
                 session=Depends(get_session),
                 settings: Settings = Depends(get_settings_dep)) -> dict:
    row_ident = get_identity_by_subject(session, ident.subject)
    if row_ident is None:
        raise HTTPException(status_code=400, detail="identity not persisted")
    if body.scope not in ("read", "write"):
        raise HTTPException(status_code=422, detail="scope must be read or write")
    if body.expires_in_days is not None and body.expires_in_days <= 0:
        raise HTTPException(status_code=422, detail="expires_in_days must be positive")
    # Bound the lifetime BEFORE any timedelta math so an enormous int can't OverflowError → 500.
    if body.expires_in_days is not None and body.expires_in_days > _MAX_EXPIRES_IN_DAYS:
        raise HTTPException(status_code=422, detail="expires_in_days must be <= 3650")
    # Guard the UUID parse (matches revoke_token/rename_token): a malformed brain_scope is a clean 422
    # at the boundary, never a raw 500 from _uuid.UUID(...) blowing up mid-handler.
    try:
        bscope = _uuid.UUID(body.brain_scope) if body.brain_scope else None
    except ValueError:
        raise HTTPException(status_code=422, detail="brain_scope must be a valid UUID")
    # Access ceiling (access-based model, industry-mainstream): a token can NEVER grant more access
    # than the caller already has on the brain it's scoped to. This applies to a COOKIE caller too —
    # the amplification gate below only fires for a presented bearer, so without this a read-only
    # grantee could mint a WRITE PAT for a brain they can only read via the normal web session. Only
    # a brain-scoped token has a single brain to check; an unscoped token (brain_scope=None) means
    # "all my brains", where write is still enforced per-brain at request time by authorize_brain.
    # Skipped in none-mode: there is no identity/grants concept there (implicit owner, NULL-owner
    # brains), so the ceiling must not fire — keeps the local single-user path byte-identical.
    if settings.auth_mode != "none" and bscope is not None:
        # A caller can only scope a token to a brain they can actually see (own or were granted) —
        # else a caller could name an arbitrary/invisible brain UUID. C3: a GROUP-granted brain counts
        # as "accessible", so thread the caller's login-fresh groups + home tenant (empty groups →
        # byte-identical). row_ident.tenant_id is the caller's own home tenant (NULL on OSS).
        if bscope not in visible_brain_ids(session, row_ident.id,
                                           groups=ident.groups, tenant_id=row_ident.tenant_id):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail="you cannot scope a token to a brain you cannot access")
        # A WRITE token requires the caller to actually hold write on that brain (owner or a write
        # grant — direct OR group). A read grantee minting write would grant more access than they have.
        if body.scope == "write" and grant_role(session, bscope, row_ident.id, "write",
                                                groups=ident.groups,
                                                tenant_id=row_ident.tenant_id) != "write":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail="a token cannot grant more access than you have on this brain")
    # The candidate token's absolute expiry (None = never). Computed BEFORE the amplification gate so
    # the gate can compare lifetimes, not just "expires vs never".
    expires_at = (datetime.now(timezone.utc) + timedelta(days=body.expires_in_days)
                  if body.expires_in_days is not None else None)
    # Defense-in-depth (red-team CRITICAL): a caller authenticated by a BEARER TOKEN must not
    # mint a token MORE powerful than the one it presents — else a leaked read/brain-scoped/expiring
    # token could bootstrap a permanent write-all PAT. A least-privilege capability can only mint an
    # equal-or-weaker one. Session-cookie callers carry no bearer → token_for_request None → gate
    # skipped (the browser owner mints freely). none-mode is "no auth / unrestricted" by contract, so
    # the gate is skipped entirely there — a stale PAT presented as a bearer must not force a false 403.
    if settings.auth_mode != "none":
        presenting = token_for_request(request, session)
        if presenting is not None:
            # scope: rank check (not a hardcoded read→write pair) so a future scope can't slip past.
            if _SCOPE_RANK.get(body.scope, 99) > _SCOPE_RANK.get(presenting.scope, 0):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                    detail="a token cannot mint one with broader scope than itself")
            if presenting.brain_scope is not None and (bscope is None or bscope != presenting.brain_scope):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                    detail="a brain-scoped token can only mint tokens confined to its own brain")
            # temporal: an expiring token cannot mint one that OUTLIVES it (subsumes the old
            # non-expiring case: a never-expiring child of an expiring parent outlives it too).
            if presenting.expires_at is not None and (expires_at is None or expires_at > presenting.expires_at):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                    detail="a token cannot mint one that outlives it")
    raw, row = mint_token(session, row_ident.id, name=body.name, scope=body.scope,
                          brain_scope=bscope, expires_at=expires_at)
    session.flush()
    # Audit the mint with a REDACTED descriptor (scope + last4 only) — NEVER the raw token value.
    record_auth_event(session, actor_id=row_ident.id, event="token.minted",
                      detail=f"scope={row.scope} last4={row.last4}")
    # The raw token is returned exactly ONCE here and never again.
    return {"id": str(row.id), "token": raw, "last4": row.last4, "scope": row.scope}


@router.get("/tokens")
def list_tokens(ident: Identity = Depends(current_identity), session=Depends(get_session)) -> list[dict]:
    row_ident = get_identity_by_subject(session, ident.subject)
    if row_ident is None:
        return []
    rows = session.execute(select(ApiToken).where(ApiToken.identity_id == row_ident.id)
                           .where(ApiToken.revoked_at.is_(None))).scalars()
    return [{"id": str(t.id), "name": t.name, "last4": t.last4, "scope": t.scope,
             "created_at": t.created_at.isoformat()} for t in rows]


@router.delete("/tokens/{token_id}", dependencies=[Depends(csrf_protect)])
def revoke_token(token_id: str, ident: Identity = Depends(current_identity),
                 session=Depends(get_session)) -> dict:
    row_ident = get_identity_by_subject(session, ident.subject)
    try:
        tid = _uuid.UUID(token_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="token not found")
    tok = session.get(ApiToken, tid)
    if tok is None or row_ident is None or tok.identity_id != row_ident.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="token not found")
    tok.revoked_at = datetime.now(timezone.utc); session.flush()
    record_auth_event(session, actor_id=row_ident.id, event="token.revoked",
                      detail=f"token_id={token_id}")
    return {"ok": True}


@router.patch("/tokens/{token_id}", dependencies=[Depends(csrf_protect)])
def rename_token(token_id: str, body: TokenPatchIn, ident: Identity = Depends(current_identity),
                 session=Depends(get_session)) -> dict:
    """Rename the caller's own token. Owner-scoped like revoke: a token that isn't yours -> 404
    (never reveal it exists). Only `name` is mutable -- scope/brain_scope are immutable by design
    (changing a token's authority silently would be a privilege-escalation footgun; mint a new one).
    A malformed uuid -> 404 (guarded, matching revoke_token) so a garbage path can't leak a 500."""
    row_ident = get_identity_by_subject(session, ident.subject)
    try:
        tid = _uuid.UUID(token_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="token not found")
    tok = session.get(ApiToken, tid)
    if tok is None or row_ident is None or tok.identity_id != row_ident.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="token not found")
    tok.name = body.name
    session.flush()
    return {"id": str(tok.id), "name": tok.name, "last4": tok.last4, "scope": tok.scope}
