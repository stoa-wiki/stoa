from __future__ import annotations

import uuid as _uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from stoa.auth.audit import record_auth_event
from stoa.auth.tokens import hash_token
from stoa.config import Settings
from stoa.models import ApiToken, Identity as IdentityRow
from stoa.oauth import store
from stoa.oauth.config import as_issuer_base
from stoa.oauth.consent import ConsentStash, PendingAuth
from stoa.oauth.tokens import (
    find_revoked_refresh,
    issue_token_pair,
    load_refresh,
    revoke_by_raw,
    revoke_family,
    rotate_refresh_token,
)


# The scope set this AS advertises + enforces at DCR — the SINGLE source of truth. stoa/mcp/server.py
# build_mcp_server derives BOTH the SDK's ClientRegistrationOptions.valid_scopes AND its default_scopes
# from this (SUPPORTED_SCOPES.split()), so they can't drift. Ordered "read write" so a stored scope is
# stable/canonical. The OAuth scope is a coarse capability hint only: the real least-privilege boundary
# is the in-app consent screen (owner grants a specific scope) + the authorize_brain chokepoint
# (per-request read/write + brain enforcement) — NOT rejecting the authorize request.
SUPPORTED_SCOPES = "read write"


def _redirect_ok(uri: str) -> bool:
    """A redirect_uri is allowed only if it is https, or loopback http (localhost/127.0.0.1/::1) —
    the RFC 7591/8252 rule that keeps codes from being redirected to an attacker over plain http."""
    p = urlsplit(uri)
    if p.scheme == "https":
        return True
    return p.scheme == "http" and (p.hostname or "") in ("localhost", "127.0.0.1", "::1")


class StoaOAuthProvider(OAuthAuthorizationServerProvider):
    """stoa's OAuth 2.1 AS provider. The SDK owns endpoint plumbing + PKCE + client-auth; this owns
    persistence, the consent broker, and token minting (over stoa's existing PAT substrate).

    Broker pattern: `authorize()` does NOT mint a code — it stashes the pending request and returns
    a URL to stoa's own in-app consent route, where the logged-in owner approves and the
    code is minted. `exchange_authorization_code()` then trades that code for a token pair here."""

    def __init__(self, *, session_factory, settings: Settings, stash: ConsentStash,
                 expected_resource: str | None = None) -> None:
        self._factory = session_factory
        self._settings = settings
        self.stash = stash
        # RFC 8707 audience binding (PINNED): the RS URL this AS's tokens are minted for
        # (e.g. "https://demo.example.com/mcp"). When set, load_access_token rejects any token
        # whose oauth_resource doesn't match — a token minted for another audience MUST NOT
        # authenticate here. None (the default, unit tests) disables the check.
        self._expected_resource = expected_resource

    def _session(self):
        # Imported lazily so tests can patch stoa.db.session_scope (the transaction boundary) while
        # production uses the real commit-on-success context manager.
        from stoa.db import session_scope
        return session_scope(self._factory)

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        with self._session() as s:
            row = store.load_client(s, client_id)
            if row is None:
                return None
            # We never hand the secret hash back out; the SDK only needs it for the DCR echo and
            # client-auth is verified separately (store.verify_client_secret) at the token endpoint.
            return OAuthClientInformationFull(
                client_id=row.client_id, client_secret=None,
                redirect_uris=row.redirect_uris,
                token_endpoint_auth_method=row.token_endpoint_auth_method,
                grant_types=row.grant_types, response_types=row.response_types,
                scope=row.scope or None, client_name=row.client_name or None)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        for uri in (client_info.redirect_uris or []):
            if not _redirect_ok(str(uri)):
                raise RegistrationError(
                    error="invalid_redirect_uri",
                    error_description="redirect_uris must be https or loopback http")
        # PINNED (requirement D): DCR registers PUBLIC clients ONLY. The SDK's
        # ClientAuthenticator verifies a request secret against the PLAINTEXT client.client_secret
        # returned by get_client — but we store only a hash and hand back client_secret=None, so a
        # CONFIDENTIAL client's secret would never actually be verified (it would be effectively
        # unauthenticated). The /register route wrapper (authorization_server_routes) already coerces
        # token_endpoint_auth_method to "none" so the SDK mints no secret. This is the second,
        # storage-level layer of that invariant (defense in depth): we NEVER persist a secret and
        # ALWAYS store method="none", regardless of what reached us. PKCE (SDK-enforced) is the
        # protection for a public client. A public client cannot present a secret, so the
        # ClientAuthenticator's "none" branch is taken and no phantom secret is expected.
        # RESILIENCY (re-attack follow-up): /register is UNAUTHENTICATED + open, so it must never
        # turn a too-wide client-controlled field into a raw 500. `client_name` is the only
        # String()-bounded attacker-controlled column here (String(255)) — redirect_uris/grant_types/
        # response_types are JSONB, scope/client_uri/logo_uri are unbounded Text, client_id is the
        # SDK-generated uuid4 (36 < 64), and method is coerced to "none" (< 40) just below. client_name
        # is a cosmetic display label (RFC 7591), so TRUNCATE it to the column width rather than reject
        # (a client must not fail to onboard over a long display name).
        client_name = (client_info.client_name or "")[:255]
        # Store a NON-EMPTY, recognized scope so the SDK's OAuthClientInformationFull.validate_scope
        # has a real allow-list at /authorize (an empty stored scope → allowed=[] → every requested
        # scope rejected → /authorize 302's error=invalid_scope instead of reaching consent).
        # DEFENSE-IN-DEPTH for the ChatGPT/Claude.ai live bug: over the real /register route the SDK's
        # RegistrationHandler already fills client_info.scope from default_scopes when a client sends
        # none (that's why the operative fix is default_scopes=SUPPORTED_SCOPES in build_mcp_server) —
        # but this guarantees a sane stored scope even if register_client is reached with an empty
        # scope directly, and it's the ONLY place unknown scopes are dropped before persistence.
        # Rule: intersect the client's requested scope with SUPPORTED_SCOPES (preserve a narrowing
        # like "read"; drop anything unrecognized so it's never persisted); empty/absent → the full
        # supported set. Least privilege is still enforced at consent + authorize_brain, not here.
        requested = set((client_info.scope or "").split())
        supported = set(SUPPORTED_SCOPES.split())
        granted = (requested & supported) or supported
        stored_scope = " ".join(s for s in SUPPORTED_SCOPES.split() if s in granted)
        with self._session() as s:
            # Defense-in-depth: wrap ONLY the persist (save_client + audit) so an UNEXPECTED store
            # failure at this open boundary degrades to a clean RFC 7591 invalid_client_metadata
            # error instead of a raw 500 — the same "no raw crash at this boundary" invariant the
            # parse boundary already holds. The redirect_uri validation above (and its
            # RegistrationError) is deliberately OUTSIDE this try. On rollback zero rows persist, so
            # the confidential-client invariant (secret=None, method="none") is never breached.
            try:
                store.save_client(
                    s, client_id=client_info.client_id, client_secret=None,
                    redirect_uris=[str(u) for u in (client_info.redirect_uris or [])],
                    token_endpoint_auth_method="none",
                    grant_types=list(client_info.grant_types), response_types=list(client_info.response_types),
                    scope=stored_scope, client_name=client_name,
                    owner_id=None, client_uri=str(client_info.client_uri or ""),
                    logo_uri=str(client_info.logo_uri or ""),
                    client_id_issued_at=client_info.client_id_issued_at,
                    client_secret_expires_at=client_info.client_secret_expires_at)
                # Audit the registration in the SAME session; the SAVEPOINT inside record_auth_event
                # isolates an audit-write failure so the client registration (added above, before the
                # savepoint) still persists — independent fate, not shared. DCR is unauthenticated (no
                # logged-in actor) → actor_id is None; detail is a redacted descriptor (client_id + a
                # COUNT of redirect_uris, never a secret — DCR mints none here).
                record_auth_event(
                    s, actor_id=None, event="oauth.client.registered",
                    detail=f"client_id={client_info.client_id} "
                           f"redirect_uris={len(client_info.redirect_uris or [])}")
            except SQLAlchemyError as exc:
                raise RegistrationError(
                    error="invalid_client_metadata",
                    error_description="client metadata could not be stored") from exc

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        # Broker: stash the pending request, return our consent URL. The code is minted later by the
        # consent-approve route once the logged-in owner approves — NOT here.
        #
        # LIVE-BUG FIX (Claude.ai ingest read-only): Claude.ai's /authorize omits the `scope` param
        # entirely (ChatGPT sends "read write"). The SDK's authorize handler then calls
        # client.validate_scope(None) → None, so params.scopes is None. Doing " ".join(None or [])
        # → "" made the consent + minted token carry EMPTY scope → a read-only token → authorize_brain
        # blocked writes (Claude's ingest failed with "your Stoa token is read-only"). Per standard
        # OAuth, an authorize request that OMITS scope means "grant me my REGISTERED scope", NOT
        # "grant me nothing" — so default an absent request scope to the client's registered scope
        # (client.scope, e.g. "read write" for a DCR client). We do NOT widen beyond what the client
        # registered, and we do NOT touch the case where the client DID send a scope (that scope is
        # already validated as a subset of the registered scope by the SDK's validate_scope). Least
        # privilege is still enforced at the consent screen (the owner sees + approves the shown scope)
        # and at authorize_brain (per-request read/write + brain enforcement). client.scope may be None
        # only if the client somehow has no registered scope (register_client defaults empty → the full
        # supported set, so a DCR client always has one) — fall back to "" to preserve prior behavior.
        requested = " ".join(params.scopes or [])
        if not requested:
            requested = client.scope or ""
        pa = PendingAuth(client_id=client.client_id, redirect_uri=str(params.redirect_uri),
                         scope=requested, resource=params.resource,
                         code_challenge=params.code_challenge, state=params.state,
                         client_name=client.client_name or client.client_id)
        rid = self.stash.put(pa)
        base = as_issuer_base(self._settings).rstrip("/")
        return f"{base}/oauth/consent/{rid}"

    async def load_authorization_code(self, client: OAuthClientInformationFull,
                                      authorization_code: str) -> AuthorizationCode | None:
        with self._session() as s:
            row = store.consume_auth_code(s, authorization_code, client_id=client.client_id)
            if row is None:
                return None
            return AuthorizationCode(
                code=authorization_code, scopes=(row.scope.split() if row.scope else []),
                expires_at=row.expires_at.timestamp(), client_id=client.client_id,
                code_challenge=row.code_challenge, redirect_uri=row.redirect_uri,
                redirect_uri_provided_explicitly=True, resource=row.resource,
                subject=(str(row.owner_id) if row.owner_id else None))

    async def exchange_authorization_code(self, client: OAuthClientInformationFull,
                                          authorization_code: AuthorizationCode) -> OAuthToken:
        if authorization_code.subject is None:
            raise TokenError(error="invalid_grant", error_description="no resource owner on code")
        try:
            owner_id = _uuid.UUID(authorization_code.subject)
        except ValueError as exc:
            raise TokenError(error="invalid_grant", error_description="invalid resource owner") from exc
        with self._session() as s:
            pair = issue_token_pair(
                s, owner_id=owner_id, client_id=client.client_id,
                scope=" ".join(authorization_code.scopes),
                resource=authorization_code.resource or "",
                access_ttl=self._settings.oauth_access_token_ttl)
        return OAuthToken(access_token=pair.access_token, token_type="Bearer",
                          expires_in=pair.expires_in, scope=pair.scope, refresh_token=pair.refresh_token)

    async def load_refresh_token(self, client: OAuthClientInformationFull,
                                 refresh_token: str) -> RefreshToken | None:
        with self._session() as s:
            row = load_refresh(s, refresh_token, client_id=client.client_id)
            if row is None:
                # Refresh reuse-detection (RFC 6819 §5.2.2.3), and it MUST live HERE: the SDK calls
                # load_refresh_token FIRST and, if it returns None, raises invalid_grant WITHOUT ever
                # calling exchange/rotate — so a replayed (already-revoked) refresh never reaches
                # rotate_refresh_token. If the presented token is a KNOWN-but-REVOKED refresh for this
                # client (i.e. a replay of a rotated-out token), kill the WHOLE family (the still-live
                # rotated descendants) — an attacker who stole an old refresh can't keep the lineage
                # alive. A garbage/unknown token (find_revoked_refresh → None) triggers no family action.
                revoked = find_revoked_refresh(s, refresh_token, client_id=client.client_id)
                if revoked is not None and revoked.family_id is not None:
                    revoke_family(s, revoked.family_id)
                    # SAVEPOINT-isolated (record_auth_event) so an audit-write failure can't undo the
                    # family revoke above. actor_id is the token owner; detail names the client only.
                    record_auth_event(s, actor_id=revoked.identity_id,
                                      event="oauth.refresh.reuse_detected",
                                      detail=f"client={client.client_id}")
                return None
            return RefreshToken(token=refresh_token, client_id=client.client_id,
                                scopes=(row.scope.split() if row.scope else []),
                                subject=str(row.identity_id))

    async def exchange_refresh_token(self, client: OAuthClientInformationFull,
                                     refresh_token: RefreshToken, scopes: list[str]) -> OAuthToken:
        # REVIEW-PINNED: enforce scope-subset — a refresh exchange MUST NOT widen
        # scope beyond the original grant. An empty request means "same as before".
        granted = set(refresh_token.scopes or [])
        requested = set(scopes) if scopes else granted
        if not requested.issubset(granted):
            raise TokenError(error="invalid_scope",
                             error_description="requested scope exceeds the original grant")
        with self._session() as s:
            row = load_refresh(s, refresh_token.token, client_id=client.client_id)
            if row is None:
                raise TokenError(error="invalid_grant", error_description="unknown refresh token")
            scope = " ".join(sorted(requested)) if requested else (row.scope or "")
            try:
                pair = rotate_refresh_token(s, raw_refresh=refresh_token.token, client_id=client.client_id,
                                            scope=scope, resource=row.oauth_resource or "",
                                            access_ttl=self._settings.oauth_access_token_ttl)
            except ValueError as exc:  # narrow TOCTOU: token revoked between load and rotate
                raise TokenError(error="invalid_grant",
                                 error_description="refresh token no longer valid") from exc
        return OAuthToken(access_token=pair.access_token, token_type="Bearer",
                          expires_in=pair.expires_in, scope=pair.scope, refresh_token=pair.refresh_token)

    async def load_access_token(self, token: str) -> AccessToken | None:
        # The SDK's RS token-verifier when the AS is ON. It accepts EITHER a PAT (kind "pat") OR an
        # audience-bound OAuth access token (kind "oauth_access") — mirroring StoaTokenVerifier (the
        # RS-only path when the AS is OFF) EXACTLY, so /mcp authenticates the same set whether or not
        # the AS is active. Restoring the PAT here is the RS-only model: a header-only client (Amazon Quick,
        # any MCP client that can't do OAuth but CAN set `Authorization: Bearer stoa_pat_…`) works when
        # the AS is on; the AS adds OAuth ON TOP of PATs, it does not replace them.
        #
        # Fail-closed ALLOWLIST: accept ONLY {"oauth_access", "pat"}. A refresh token (kind
        # "oauth_refresh") is NEVER an RS bearer (it belongs only at the AS /token endpoint), and any
        # unknown/future kind (a device-code or service token added later) is rejected — matching the
        # allowlist shape of identity_from_bearer / load_refresh (a denylist would fail OPEN on a new kind).
        #
        # RFC 8707 audience binding applies ONLY to oauth_access (a token minted for a SPECIFIC RS): a
        # token whose oauth_resource names another audience is not valid here. A PAT carries NO
        # oauth_resource (it is a general credential the owner minted, valid on any of this instance's
        # surfaces) → it is NOT audience-bound and the check is skipped for it — do NOT reject a PAT for
        # lacking an audience (same as StoaTokenVerifier: "PATs carry no audience → skip").
        #
        # Hot path: ONE query, and we check kind FIRST so a refresh/unknown token is rejected without a
        # wrong-endpoint stamp. This method does a DIRECT row lookup (no identity_from_bearer) and does
        # NOT stamp last_used_at — keep it that way (introducing identity_from_bearer here would
        # double-stamp with the tool-body resolve). Confinement (scope + brain_scope) is NOT re-checked
        # here: it is enforced downstream at authorize_brain when the tool body resolves the same bearer
        # — so widening WHAT authenticates does not widen WHAT the credential can do.
        with self._session() as s:
            row = s.execute(
                select(ApiToken).where(ApiToken.token_hash == hash_token(token))).scalars().first()
            if row is None or row.revoked_at is not None:
                return None
            if row.kind not in ("oauth_access", "pat"):   # oauth_refresh + unknown → rejected (fail-closed)
                return None
            if row.expires_at is not None and row.expires_at < datetime.now(timezone.utc):
                return None
            # RFC 8707 audience binding (PINNED) — oauth_access ONLY: reject a token minted for a
            # DIFFERENT resource. A PAT (oauth_resource None) is not audience-bound → skipped.
            if (row.kind == "oauth_access" and self._expected_resource is not None
                    and (row.oauth_resource or "") != self._expected_resource):
                return None
            ir = s.get(IdentityRow, row.identity_id)
            if ir is None:
                return None
            return AccessToken(token=token, client_id=row.client_id or "",
                               scopes=(row.scope.split() if row.scope else []),
                               resource=row.oauth_resource, subject=ir.subject,
                               expires_at=int(row.expires_at.timestamp()) if row.expires_at else None)

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        with self._session() as s:
            revoke_by_raw(s, token.token)
