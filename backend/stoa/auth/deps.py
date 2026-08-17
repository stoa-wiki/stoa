from __future__ import annotations

import uuid

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from stoa.api.deps import get_session, get_settings_dep
from stoa.auth.identity import Identity, effective_groups_max_age, fresh_groups, resolve_none
from stoa.auth.proxy import read_proxy_identity
from stoa.auth.session import COOKIE_NAME
from stoa.config import Settings
from stoa.repository_auth import get_identity_by_subject


def _session_store(request: Request):
    return request.app.state.session_store  # set in create_app


def actor_identity_id(session: Session, ident: Identity) -> uuid.UUID | None:
    """The SERVER-DERIVED acting identity id for audit attribution (query-log / curate Events).

    Resolved SOLELY from the authenticated `current_identity` — NEVER from a request body / tool
    param (that would be spoofable; mirrors the auto_write invariant). Returns:
      * none-mode → None (no real actor; NULL keeps single-user byte-identical),
      * else the caller's persisted `identities.id` (via get_identity_by_subject) as a PLAIN UUID,
      * None if a non-none identity can't be resolved to a row.

    NON-RAISING by contract: it's an attribution stamp, not an auth wall — callers that need to
    fail-closed on access already did so upstream (chat's _brain_ids 404, maintenance's
    require_curation). Do NOT unify this with MCP's owner_id_for, which RAISES on an unresolved row
    (that path has no such upstream guard). Returned as a plain UUID (not an ORM object) so it
    survives into a detached-session write (e.g. the streaming /ask finally block)."""
    if ident.source == "none":
        return None
    row = get_identity_by_subject(session, ident.subject)
    return row.id if row is not None else None


def _persisted(session: Session, ident: Identity, settings: Settings) -> Identity:
    """Persist/load the identity row for a verified proxy/oidc caller BEFORE returning it, so a row
    ALWAYS exists downstream (fixes the owner_id=None collapse: with no row, authorize_brain resolved
    owner_id to None and grant_role's implicit-owner branch handed every proxy user write on every
    NULL-owner brain — red-team CRITICAL). claim_or_load_identity is idempotent (loads if the subject
    exists, else creates the row TOCTOU-safely), so this is safe to call on every request. We return a
    value-object Identity carrying the PERSISTED row's fields (subject/email/display_name/is_owner)
    with the resolution `source` preserved, so authorize_brain/_brain_ids/_owner_id_for resolve a real
    owner_id. The bearer/token path is NOT routed here — a token already maps to a persisted identity
    row by construction (identity_from_bearer), so re-persisting would be a no-op.

    Owner-bootstrap: this path only DECIDES ownership on a FIRST-sight caller with no row yet (returning
    callers early-return on the existing row, so owner_eligible is moot for them). A proxy caller has no
    email_verified claim — the proxy guard already vouched for provenance — so eligibility is the owner
    allowlist alone: empty allowlist → the first proxy caller is owner (today's behavior); a non-empty
    allowlist → only a designated (canonical) email may claim ownership. For an oidc-session persist the
    row was already created by the callback→linking path (which set is_owner correctly), so this is a
    consistent no-op there."""
    from stoa.auth.bootstrap import _email_allowed, provision_identity
    row = provision_identity(session=session, ident=ident,
                             owner_eligible=_email_allowed(settings, ident.email))
    # C3: carry the caller's login-fresh group snapshot on the Identity, computed ONCE here (the
    # freshness gate lives at resolution — see fresh_groups — so the access layer just receives already
    # freshness-filtered groups). Empty for a non-group deployment → byte-identical.
    return Identity(subject=row.subject, email=row.email, display_name=row.display_name,
                    is_owner=row.is_owner, source=ident.source,
                    groups=fresh_groups(row.groups, row.groups_stamped_at,
                                        effective_groups_max_age(settings)))


def resolve_caller(request, settings: Settings, session, session_store) -> "Identity | None":
    """Resolve the caller to a PRE-PERSIST Identity by mode, or None if no valid credential — WITHOUT
    provisioning/persisting (that stays in current_identity). Shared by current_identity AND an optional
    tenant-arming middleware so the tenant that middleware arms can never drift from the identity the
    route authorizes. Resolution ORDER is identical to the historical current_identity: none-mode →
    implicit owner; then bearer first (any non-none mode), then proxy, then oidc; else None.

    `session_store` is passed in (current_identity supplies `_session_store(request)`; the middleware
    supplies the app's session store from the ASGI scope) so this helper takes no `request.app`
    dependency and can run outside the FastAPI request-dependency graph."""
    if settings.auth_mode == "none":
        return resolve_none()

    # Bearer token path. Guard ONLY the import (stoa.auth.tokens may be absent in a partial build) —
    # never wrap the call, so a real error inside identity_from_bearer isn't swallowed.
    try:
        from stoa.auth.tokens import identity_from_bearer
    except ImportError:
        identity_from_bearer = None
    if identity_from_bearer is not None:
        auth_header = request.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            # allow_oauth defaults False → OAuth access/refresh tokens are rejected on /api; they are
            # usable ONLY on /mcp where they're audience-bound. `settings` threads the group-freshness
            # ceiling so a PAT caller's login-fresh groups (C3) are carried on the resolved Identity.
            ident = identity_from_bearer(session, auth_header[7:].strip(), settings=settings)
            if ident is not None:
                return ident  # already a persisted token identity — no persist needed

    if settings.auth_mode == "proxy":
        peer = request.client.host if request.client else ""
        ident = read_proxy_identity(settings, dict(request.headers), peer_ip=peer)
        if ident is not None:
            return ident  # pre-persist; current_identity persists it

    if settings.auth_mode == "oidc":
        sid = request.cookies.get(COOKIE_NAME)
        ident = session_store.lookup(sid) if session_store is not None else None
        if ident is not None:
            return ident  # pre-persist; current_identity persists it

    return None


def current_identity(request: Request,
                     settings: Settings = Depends(get_settings_dep),
                     session: Session = Depends(get_session)) -> Identity:
    """Resolve the caller by mode (see resolve_caller). Accepts EITHER a session cookie (browser) OR a
    bearer token (CLI/MCP). Fail-closed: a non-none mode with no valid credential is 401, never
    silently the owner. A resolved proxy/oidc caller is PERSISTED before returning (see
    _persisted) so a real owner_id always exists downstream — never the None collapse; none/token are
    already final (none = implicit owner, token = an already-persisted identity row)."""
    ident = resolve_caller(request, settings, session, _session_store(request))
    if ident is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated",
                            headers={"WWW-Authenticate": "Bearer"})
    if ident.source in ("proxy", "oidc"):
        return _persisted(session, ident, settings)
    return ident  # none (implicit owner) / token (already a persisted row) — no persist


def require_authenticated(ident: Identity = Depends(current_identity)) -> Identity:
    """Systemic fail-closed net (Finding C). Attached as a router-level dependency on every
    non-public router so a route that FORGETS its own auth dependency is still NOT reachable
    unauthenticated in a non-none mode — that omission is exactly how the /settings routes shipped
    open. It funnels through current_identity, so: none-mode → implicit owner (no-op, byte-identical);
    non-none mode with no valid credential → 401 before the route body runs. Belt-and-suspenders on
    top of each route's own dep; it resolves the SAME overridable current_identity, so tests that
    inject an identity via dependency_overrides are unaffected. The public routers (auth login/config/
    callback, health) intentionally do NOT carry this guard."""
    return ident


def require_owner(request: Request, settings: Settings = Depends(get_settings_dep),
                  session: Session = Depends(get_session),
                  ident: Identity = Depends(current_identity)) -> Identity:
    """Instance-admin gate: the authenticated caller must be the instance owner. In none-mode the
    implicit owner is the operator (resolve_none → is_owner=True), so none-mode is unaffected. Used
    to fail-closed the instance-level settings ops (repointing the LLM provider, credential
    validation) that shipped with no auth (red-team CRITICAL). A read-scoped PAT still carries its
    identity's is_owner — this gates on owner, not token scope (the owner's own capability)."""
    if not ident.is_owner:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Owner only.")
    return ident


def authorize_brain(session: Session, request: Request, ident: Identity,
                    brain_id: uuid.UUID, min_role: str, *,
                    not_found_detail: str = "brain not found") -> None:
    """Authorize `ident` for `brain_id` at >= min_role. Raises 404 (no access / not found —
    indistinguishable) or 403 (has read, needs write / read-only token). The single authorization
    codepath, shared by require_brain (path brain_id) and require_source/require_job (resolved).
    `not_found_detail` lets source/job callers say 'source not found' / 'job not found' instead of
    leaking that the id mapped to a real brain they can't see."""
    from stoa.repository_auth import get_identity_by_subject, grant_role
    from stoa.auth.roles import role_satisfies
    row = None if ident.source == "none" else get_identity_by_subject(session, ident.subject)
    owner_id = row.id if row is not None else None
    # Defense-in-depth: the `owner_id is None` implicit-owner branch in grant_role is for none-mode
    # ONLY. current_identity now persists every proxy/oidc caller, so a non-none identity ALWAYS has
    # a real owner_id here. If it somehow doesn't (a persist failure / race), treating None as the
    # implicit owner would re-open the red-team CRITICAL — so fail-closed 401 instead of falling
    # through to the NULL-owner path.
    if ident.source != "none" and owner_id is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Identity could not be resolved.",
                            headers={"WWW-Authenticate": "Bearer"})
    # C3: thread the caller's login-fresh groups + home tenant so a GROUP grant can satisfy the role
    # (the tenant filter confines group matching to the caller's tenant). Empty groups (none-mode /
    # no group claim configured) → the group lookup is skipped → byte-identical.
    caller_tenant = row.tenant_id if row is not None else None
    role = grant_role(session, brain_id, owner_id, min_role,
                      groups=ident.groups, tenant_id=caller_tenant)
    if role is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found_detail)
    # A token is a capability weaker than the identity that minted it (least privilege).
    # ONE token lookup feeds both confinement checks below.
    if ident.source == "token":
        from stoa.auth.tokens import token_for_request
        tok = token_for_request(request, session)
        # brain_scope: a token scoped to a SINGLE brain must not reach any other — 404 (not 403):
        # don't even reveal the brain exists to a token that isn't scoped to it (this check precedes
        # the read/write 403 so scope-to-another-brain never leaks write-vs-read either).
        if tok is not None and tok.brain_scope is not None and tok.brain_scope != brain_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found_detail)
        # scope: a read-scoped token can never satisfy a write route, even if the underlying identity
        # has write on the brain. SET semantics (matching exchange_refresh_token): a PAT's scope is
        # "read"/"write", but an OAuth token's is OAuth-style space-separated ("read write"), so a
        # `!= "write"` compare would wrongly deny a legitimately write-granted OAuth client. Write is
        # satisfied when "write" is a member of the space-separated scope.
        scope = tok.scope if tok else "read"
        if min_role == "write" and "write" not in scope.split():
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail="This token is read-only.")
    # Rank-based: identical to the old `role != "write"` for today's read/write/owner
    # (owner arrives as "write"), but a new role slots in via one ROLE_RANK entry with no rewrite here.
    if not role_satisfies(role, min_role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="You have read-only access to this brain.")


def authorize_brain_owner(session: Session, request: Request, ident: Identity,
                          brain_id: uuid.UUID, *,
                          not_found_detail: str = "brain not found") -> None:
    """Authorize `ident` as the OWNER of `brain_id` (not merely a write-grantee). The gate for the
    owner-ONLY posture setters (set_auto_write / set_curation_shared) that weaken a brain's review gate.

    The per-brain owner check for pooled multi-tenant. `require_owner` gates the
    INSTANCE-owner flag (the operator posture), and `authorize_brain(...,'write')` confines the token
    scope + requires SOME write role on THIS brain — but neither proves the caller OWNS this brain. Once
    pooled multi-tenant roles exist, an instance-owner who ALSO holds a WRITE GRANT on ANOTHER owner's
    brain would pass both layers and could flip that brain's review gate = a cross-owner escalation
    (weakening a stranger's write/maintenance gate). This adds the missing check: the caller must be the
    brain's ACTUAL owner.

    Layering (called AFTER authorize_brain(...,'write') in the setter, so scope confinement + the 404/403
    read/write semantics + the fail-closed 401 already ran):
      * none-mode: the implicit owner OWNS the NULL-owner brains (brain.owner_id is None) → allowed.
        Byte-identical single-user (a none-mode caller flipping their own local brain is unchanged).
      * a non-none caller: allowed IFF brain.owner_id == the caller's persisted identity id. A write-
        GRANTEE (owner_id != caller) is 403'd — they hold write, but not ownership of the posture.

    Resolves owner_id the SAME way authorize_brain does (a non-none caller is guaranteed a real owner_id
    here — the None-collapse is already fail-closed inside authorize_brain, which the setter calls first)."""
    from stoa.repository_auth import get_identity_by_subject
    from stoa.models import Brain
    owner_id = None if ident.source == "none" else (
        (r := get_identity_by_subject(session, ident.subject)) and r.id or None)
    if ident.source != "none" and owner_id is None:
        # Defence-in-depth: an unresolvable non-none identity is fail-closed 401 (mirrors authorize_brain).
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Identity could not be resolved.",
                            headers={"WWW-Authenticate": "Bearer"})
    brain = session.get(Brain, brain_id)
    if brain is None:  # defensive: authorize_brain already 404'd if it didn't exist
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found_detail)
    is_owner = (brain.owner_id is None) if ident.source == "none" else (brain.owner_id == owner_id)
    if not is_owner:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the brain's owner can change this setting.")


def is_brain_owner(session: Session, request: Request, ident: Identity,
                   brain_id: uuid.UUID) -> bool:
    """Non-raising sibling of authorize_brain_owner: return True IFF `ident` OWNS `brain_id`, else False
    — NEVER raising. The models-share gate (put_brain_models) needs a boolean owner check to decide
    ALLOW-vs-consult-the-flag, not an auth wall (authorize_brain('write') already ran on the route to
    fence scope + access), so an unresolvable identity / missing brain must resolve to "not owner"
    (False) — a fail-closed default that then falls through to the models_shared check — rather than a
    thrown 401/404.

    Resolves owner_id the SAME way authorize_brain / authorize_brain_owner do (so the owner decision can
    never diverge between the wall and the gate):
      * none-mode: the implicit owner OWNS the NULL-owner brains → True when brain.owner_id is None.
        Byte-identical single-user (a none-mode caller always owns their local NULL-owner brains).
      * a non-none caller: True IFF brain.owner_id == the caller's persisted identity id; an unresolvable
        non-none identity (no row) → False (never the implicit-owner path — that's none-mode ONLY).
      * missing brain → False."""
    from stoa.repository_auth import get_identity_by_subject
    from stoa.models import Brain
    owner_id = None if ident.source == "none" else (
        (r := get_identity_by_subject(session, ident.subject)) and r.id or None)
    if ident.source != "none" and owner_id is None:
        return False  # unresolvable non-none identity is never the implicit owner (fail-closed).
    brain = session.get(Brain, brain_id)
    if brain is None:
        return False
    return (brain.owner_id is None) if ident.source == "none" else (brain.owner_id == owner_id)


def authorize_curation(session: Session, request: Request, ident: Identity,
                       brain_id: uuid.UUID, *,
                       not_found_detail: str = "brain not found") -> None:
    """Authorize `ident` to run on-demand MAINTENANCE (lint/prune) on `brain_id`. This is the
    Phase-1 access model — TIGHTER than the old require_brain("write"): maintenance is an owner action,
    a write-grantee gets in ONLY when the owner opted the brain into curation_shared.

      * The brain OWNER: always.
      * A WRITE-grantee: only when brain.curation_shared is True (owner opt-in, set via the owner-only
        setter; the agent can never set it — the same load-bearing invariant as auto_write).
      * A READ-grantee: never (403 from the authorize_brain('write') layer — has read, needs write).
      * Out-of-scope / cross-owner / nonexistent brain, or a read-only/mis-scoped token: 404/403 from
        authorize_brain (its fail-closed semantics: 404 = 'don't confirm it exists', 403 = read-only).

    Layering (identical chokepoint discipline to set_auto_write):
      1. authorize_brain(..., 'write') — confines the token scope + resolves owner_id fail-closed
         (401 on an unresolvable non-none identity) + 404 for no-access + 403 for a read-only token or
         a read-grantee. After it returns the caller holds >= write on THIS brain and it exists.
      2. The curation_shared tighten — a non-owner write-grantee needs the owner's opt-in, else 403."""
    from stoa.repository_auth import get_identity_by_subject
    from stoa.models import Brain
    # Step 1: the standard write chokepoint (scope confinement + 404/403 semantics + fail-closed 401).
    authorize_brain(session, request, ident, brain_id, "write", not_found_detail=not_found_detail)
    # After authorize_brain passes: the brain exists and the caller holds >= write. Resolve owner_id
    # the SAME way authorize_brain does (a non-none caller is guaranteed a real owner_id here — the
    # None-collapse is already fail-closed inside authorize_brain).
    owner_id = None if ident.source == "none" else (
        (r := get_identity_by_subject(session, ident.subject)) and r.id or None)
    brain = session.get(Brain, brain_id)
    if brain is None:  # defensive: authorize_brain already 404'd if it didn't exist
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found_detail)
    is_owner = (brain.owner_id is None) if ident.source == "none" else (brain.owner_id == owner_id)
    if is_owner:
        return
    # A non-owner write-grantee: allowed only when the owner shared curation on this brain.
    if brain.curation_shared:
        return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                        detail="Maintenance is owner-only for this brain.")


def require_curation():
    """Dependency factory: authorize the caller to run maintenance on the `{brain_id}` path param
    (see authorize_curation). Returns the validated brain uuid. Mirrors require_brain's shape."""
    def _dep(brain_id: str, request: Request,
             settings: Settings = Depends(get_settings_dep),
             session: Session = Depends(get_session),
             ident: Identity = Depends(current_identity)) -> uuid.UUID:
        try:
            bid = uuid.UUID(brain_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="brain not found")
        authorize_curation(session, request, ident, bid)
        return bid

    return _dep


def require_brain_owner(min_role: str = "read",
                        *, detail: str = "Only the brain's owner can export it."):
    """Dependency factory: authorize the caller as the OWNER of the `{brain_id}` path param at
    >= min_role. Returns the validated brain uuid. Mirrors require_brain / require_curation's shape.

    `detail` is the 403 message when a visible non-owner (read/write grantee) is refused; it defaults to
    the export message (export is the original caller, so /export stays byte-identical) but a caller
    passes an action-specific message (e.g. group-grant mutation — an owner-only, blast-radius-amplifying
    action) so the refusal reads truthfully for that route.

    Two layers, in order:
      1. authorize_brain(min_role) — existence/404 + token brain-scope confinement (404, before any
         403) + read/write scope 403 + fail-closed 401 on an unresolvable non-none identity. After it
         returns, the brain exists and the caller holds >= min_role on THIS brain.
      2. is_brain_owner — the caller must actually OWN the brain (not merely hold a grant). A non-owner
         who nonetheless has access (read/write grantee) is 403'd here — they can SEE the brain, so 404
         (existence-hide) is moot; 403 truthfully says why they can't (not the owner). none-mode's
         implicit owner OWNS the NULL-owner brains → byte-identical single-user (unchanged).

    For owner-ONLY actions like POST /export where a mere read-grantee must NOT walk off with the whole
    portable bundle. min_role defaults to "read": export is a read-shaped copy, so an owner's READ-only
    PAT still exports — the tightening is on OWNERSHIP, not token scope. Reuses the SAME owner-resolution
    primitives as authorize_brain_owner / authorize_curation (is_brain_owner), so the owner decision can
    never diverge across the auth surface."""
    def _dep(brain_id: str, request: Request,
             settings: Settings = Depends(get_settings_dep),
             session: Session = Depends(get_session),
             ident: Identity = Depends(current_identity)) -> uuid.UUID:
        try:
            bid = uuid.UUID(brain_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="brain not found")
        authorize_brain(session, request, ident, bid, min_role)
        if not is_brain_owner(session, request, ident, bid):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)
        return bid

    return _dep


def authorize_brain_erase(session: Session, request: Request, ident: Identity,
                          brain_id: uuid.UUID, *,
                          not_found_detail: str = "brain not found") -> None:
    """Authorize `ident` to ERASE (permanently destroy) `brain_id` — the right-to-purge control.

    Erasing a brain is STRICTLY MORE than editing its content, so it is OWNER-ONLY and TIGHTER than
    every content route (tighter even than export). Allowed for:
      * the BRAIN's OWNER (is_brain_owner — none-mode's implicit owner OWNS the NULL-owner brains, so
        single-user erase is byte-identical), OR
      * the INSTANCE owner (ident.is_owner) as SUPER-ADMIN — the operator's right-to-purge (e.g. to
        honour an erasure request for a departed user's brain they don't personally own).
    A read/write GRANTEE and a stranger are ALL 404'd — a UNIFORM existence-hide for a destructive op.
    This is deliberately STRICTER than export's 403-for-visible-grantees (require_brain_owner): for
    irreversible erasure we don't even confirm the brain EXISTS to a non-owner, so a leaked/mis-scoped
    grantee credential can't probe which brains are erasable.

    Token least-privilege still applies, ordered so 403 can never leak existence:
      1. a brain-scoped PAT pointed at ANOTHER brain is 404'd FIRST (before anything is revealed —
         same 404 authorize_brain uses for brain_scope confinement);
      2. then the ownership/super-admin check (non-owner → 404);
      3. THEN a read-only PAT is refused (403) — erasure is the most destructive write, so a read-only
         capability may never trigger it. Placed after step 2 so it is reached only by an already-
         authorized owner/admin (the 403 reveals nothing a non-owner could exploit).
    Resolves ownership via the SAME primitives as authorize_brain_owner/is_brain_owner, so the owner
    decision can never diverge across the auth surface."""
    from stoa.auth.tokens import token_for_request
    from stoa.models import Brain
    tok = token_for_request(request, session) if ident.source == "token" else None
    # 1. Token brain-scope confinement (least privilege) — a PAT scoped to a DIFFERENT brain must not
    #    even learn this brain exists: 404, before ownership, exactly like authorize_brain.
    if tok is not None and tok.brain_scope is not None and tok.brain_scope != brain_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found_detail)
    # 2. Existence + ownership: the brain must exist AND the caller must OWN it (or be the instance
    #    owner). Any non-owner — grantee OR stranger — is 404'd (uniform existence-hide for erasure).
    brain = session.get(Brain, brain_id)
    authorized = brain is not None and (
        is_brain_owner(session, request, ident, brain_id) or ident.is_owner)
    if not authorized:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found_detail)
    # 3. A read-only PAT can never erase (destructive ⇒ needs write). Reached only by an authorized
    #    owner/admin, so the 403 leaks nothing. SET semantics (mirrors authorize_brain): write is
    #    satisfied when "write" is a member of the (possibly space-separated OAuth) scope.
    if tok is not None and "write" not in (tok.scope or "read").split():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="This token is read-only.")


def require_brain_erase():
    """Dependency factory: authorize the caller to ERASE the `{brain_id}` path param (see
    authorize_brain_erase — owner/instance-owner only; every non-owner 404'd). Returns the validated
    brain uuid. Mirrors require_brain_owner's shape."""
    def _dep(brain_id: str, request: Request,
             settings: Settings = Depends(get_settings_dep),
             session: Session = Depends(get_session),
             ident: Identity = Depends(current_identity)) -> uuid.UUID:
        try:
            bid = uuid.UUID(brain_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="brain not found")
        authorize_brain_erase(session, request, ident, bid)
        return bid

    return _dep


def require_brain(min_role: str = "read"):
    """Dependency factory: authorize the caller for the `{brain_id}` path param at >= min_role,
    else 404 (read) / 403 (write). Returns the validated brain uuid. 404-not-403 for reads so we
    don't confirm a brain's existence to someone with no access."""
    def _dep(brain_id: str, request: Request,
             settings: Settings = Depends(get_settings_dep),
             session: Session = Depends(get_session),
             ident: Identity = Depends(current_identity)) -> uuid.UUID:
        try:
            bid = uuid.UUID(brain_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="brain not found")
        authorize_brain(session, request, ident, bid, min_role)
        return bid

    return _dep


def require_source(min_role: str = "read"):
    """Authorize the caller for the brain that owns `{source_id}`. 404 (as 'source not found') if the
    source doesn't exist OR the caller can't access its brain — never leak that the id is real."""
    def _dep(source_id: str, request: Request,
             settings: Settings = Depends(get_settings_dep),
             session: Session = Depends(get_session),
             ident: Identity = Depends(current_identity)) -> uuid.UUID:
        from stoa.models import Source
        try:
            sid = uuid.UUID(source_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="source not found")
        src = session.get(Source, sid)
        if src is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="source not found")
        authorize_brain(session, request, ident, src.brain_id, min_role,
                        not_found_detail="source not found")
        return sid

    return _dep


def require_job(min_role: str = "read"):
    """Authorize the caller for the brain that owns `{job_id}`. 404 (as 'job not found') if the job
    doesn't exist OR the caller can't access its brain — never leak that the id is real."""
    def _dep(job_id: str, request: Request,
             settings: Settings = Depends(get_settings_dep),
             session: Session = Depends(get_session),
             ident: Identity = Depends(current_identity)) -> uuid.UUID:
        from stoa.models import IngestJob
        try:
            jid = uuid.UUID(job_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="job not found")
        job = session.get(IngestJob, jid)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="job not found")
        authorize_brain(session, request, ident, job.brain_id, min_role,
                        not_found_detail="job not found")
        return jid

    return _dep
