import asyncio
import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from stoa.api import deps
from stoa.api.routes import brains, chat, conversations, graph, health, ingest, library, maintenance, onboarding, pages, usage
from stoa.api.routes import settings as settings_routes
from stoa.ingest.dispatch import dispatch
from stoa.ingest.runner import recover_orphaned_jobs, resume_job
from stoa.providers.document import get_converter
from stoa.providers.llm import get_llm
from stoa.providers.storage import get_storage

log = logging.getLogger(__name__)


def create_app(
    *,
    settings=None,
    session_factory=None,
    providers=None,
    extra_routers=(),
    extra_middleware=(),
    lifespan_hooks=(),
) -> FastAPI:
    """Build the stoa FastAPI app.

    All parameters are OPTIONAL keyword-only seams so an optional deployment layer can compose on top
    of this engine WITHOUT editing it. Every default keeps today's zero-config
    behavior byte-identical: no args => the exact single-user `docker compose up` / auth_mode=none
    app that shipped before this seam existed.

      settings / session_factory  -- resolved from the process-global `deps._settings` /
        `deps._session_factory` AT CALL TIME when None (NOT as signature defaults -- that would bind
        the pre-monkeypatch globals at import and break the conftest fixtures that patch deps after
        import). An optional deployment layer can inject its own (e.g. a per-tenant settings object /
        pooled factory). Whatever is resolved is stashed on `app.state.settings` /
        `app.state.session_factory`, and
        that is the SINGLE injection channel the request path reads: `get_settings_dep` /
        `get_session` / `get_session_factory_dep` resolve from `request.app.state`, falling back to
        the module global only when there is no request. So `create_app(settings=<auth on>)` ALONE
        now flips BOTH construction-time config (docs on/off, security-headers/CSP/HSTS middleware,
        CORS tightening) AND request-time `/api` auth ENFORCEMENT -- no `deps._settings` poke, and
        no boot guard, are needed (both removed; an injected layer no longer pokes the globals).
      providers  -- an optional {"llm"/"storage"/"converter": instance} dict. Injected instances win
        per-key; any un-injected key is built from settings exactly as before. Threaded into BOTH
        the MCP build AND the ingest-recovery sweep so injected providers serve every path.
        NOTE (seam boundary): HTTP `/api` routes still resolve providers/settings per-request via
        `deps` DI (get_llm_dep/get_storage_dep), NOT this dict — so `create_app(providers=...)`
        reaches the MCP surface + the sweep but does NOT yet feed `/api`. Per-request injection on
        the `/api` path is the credential-resolver seam (stoa/providers/credentials.py); an
        injected layer wires it there, so don't expect `create_app(providers=...)` alone to change `/api`.
      extra_routers  -- routers included BEFORE the SPA catch-all so the GET `/{full_path:path}`
        shell can't shadow them; the engine's own mount order is preserved.
      extra_middleware  -- middleware classes added on top of the engine's auth-gated stack.
      lifespan_hooks  -- async-context-manager factories taking `app`, entered inside the engine
        lifespan (after the sweep/MCP-session setup) and unwound on shutdown."""
    settings = settings if settings is not None else deps._settings
    session_factory = session_factory if session_factory is not None else deps._session_factory
    providers = providers or {}

    # Per-key provider resolution: an injected instance wins; otherwise build from settings
    # exactly as before. Used at BOTH the MCP build and in _sweep so injected providers reach
    # every path, not just one. `build` is the today's-behavior fallback factory for that key.
    def _resolve_provider(key, build):
        return providers[key] if key in providers else build(settings)

    from stoa.auth.config import validate_auth_config
    from stoa.auth.session import SessionStore
    validate_auth_config(settings)  # fail-closed: refuses to boot on unsafe/incomplete auth config

    # The MCP server, mounted at /mcp below. Built here so its session manager can be nested into
    # the app lifespan (the SDK's Streamable-HTTP transport requires session_manager.run() to be
    # entered inside the parent lifespan — a mounted sub-app's own lifespan is NOT run by Starlette).
    # with_http_auth wires the PAT verifier + RFC 9728 discovery only when auth is on; in none-mode
    # the mount is unauthenticated and byte-identical to local stdio.
    from stoa.mcp.server import (
        authorization_server_routes, bare_mcp_route, build_mcp_server, protected_resource_routes,
        strip_baked_as_routes)
    from stoa.providers.document import get_converter as _get_conv
    from stoa.providers.llm import get_llm as _get_llm
    from stoa.providers.storage import get_storage as _get_storage
    _mcp = build_mcp_server(
        settings=settings, session_factory=session_factory,
        providers={"llm": _resolve_provider("llm", _get_llm),
                   "storage": _resolve_provider("storage", _get_storage),
                   "converter": _resolve_provider("converter", _get_conv)},
        with_http_auth=True)
    # RFC 9728 discovery doc(s), hosted at the ORIGIN ROOT (not under the /mcp mount) so the URL
    # FastMCP advertises in its 401 WWW-Authenticate header actually resolves. Empty in none-mode
    # (nothing to advertise). See protected_resource_routes() for the full rationale.
    _mcp_discovery_routes = protected_resource_routes(_mcp)
    # OAuth 2.1 AS routes: when the AS path is active, FastMCP ALSO bakes /authorize,
    # /token, /register, /revoke, /.well-known/oauth-authorization-server INTO the /mcp sub-app.
    # Serving those under the mount is both wrong (they'd land at /mcp/authorize — where no client's
    # discovery points) and UNSAFE (an un-coerced /mcp/register would let a confidential client
    # register and then bypass /token secret verification). So strip them from the sub-app and lift
    # ONLY the coerced, root-hosted copies (public-only /register) onto the parent app at the origin
    # root, matching the issuer the AS metadata advertises. Empty list off the AS path.
    _mcp_as_routes = authorization_server_routes(_mcp)
    # Build the mounted sub-app ONCE (streamable_http_app() constructs a NEW Starlette instance each
    # call — only the session manager is memoized), strip its baked AS routes on THAT instance, then
    # mount exactly it below. No-op strip off the AS path.
    _mcp_sub_app = _mcp.streamable_http_app()
    strip_baked_as_routes(_mcp_sub_app)

    def _sweep() -> None:
        # Runs in a worker thread (see asyncio.to_thread below) so the synchronous reschedules
        # (the full ingest pipeline) never block the event loop.
        storage = _resolve_provider("storage", get_storage)
        converter = _resolve_provider("converter", get_converter)
        llm = _resolve_provider("llm", get_llm)

        def _reschedule(job_id: uuid.UUID) -> None:
            # Enqueue seam: the DEFAULT runs `resume_job` INLINE (synchronously off the event
            # loop, exactly as the sweep did before). An injected dispatcher ignores `run` and
            # enqueues the resume by identity (job_id/kind), rebuilding worker-side from job_input.
            dispatch(lambda: resume_job(session_factory=session_factory, settings=settings,
                                        storage=storage, converter=converter, llm=llm, job_id=job_id),
                     job_id=job_id, kind="resume")

        recover_orphaned_jobs(session_factory, settings, _reschedule=_reschedule)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Reclaim jobs orphaned by a previous crash/restart, then sweep periodically. Both the
        # startup sweep and each periodic tick run off the event loop (to_thread), because the
        # sweep's reschedules run the full synchronous ingest pipeline inline.
        #
        # The MCP session manager MUST run inside this lifespan: the mounted /mcp sub-app carries
        # its own lifespan, but Starlette does NOT run a mounted sub-app's lifespan, so without this
        # every /mcp request fails with "session manager not initialized". Enter it FIRST (via an
        # AsyncExitStack that unwinds it last) so it wraps the whole app lifetime; the exit stack
        # guarantees a clean shutdown even if the sweep/task setup raises.
        import contextlib

        async with contextlib.AsyncExitStack() as stack:
            await stack.enter_async_context(_mcp.session_manager.run())

            await asyncio.to_thread(_sweep)

            # Injected lifespan hooks: async-CM factories taking `app`, entered on the
            # same stack so they unwind in reverse order on shutdown. Empty by default -> no-op.
            for _hook in lifespan_hooks:
                await stack.enter_async_context(_hook(app))

            async def _periodic():
                while True:
                    await asyncio.sleep(settings.ingest_recovery_sweep_interval)
                    try:
                        await asyncio.to_thread(_sweep)
                    except Exception:  # keep ticking — a transient blip must not kill recovery
                        log.exception("ingest recovery sweep failed; will retry next interval")

            task = asyncio.create_task(_periodic())
            try:
                yield
            finally:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    # Interactive docs (/docs, /redoc, /openapi.json) publish the full API schema unauthenticated.
    # Fine locally, but on a deployed auth-enabled instance it's a free recon surface, so turn them
    # OFF whenever auth is on. none-mode keeps the default URLs — local dev keeps its docs. (Set at
    # construction because FastAPI wires these routes in __init__; can't be toggled afterward.)
    _docs_kw: dict = {} if settings.auth_mode == "none" else dict(
        docs_url=None, redoc_url=None, openapi_url=None)
    app = FastAPI(title="stoa", version="0.1.0", lifespan=lifespan, **_docs_kw)
    # The resolved seams, exposed for injected layers + tests (harmless in the default path).
    app.state.settings = settings
    app.state.session_factory = session_factory
    app.state.resolve_provider = _resolve_provider

    # Install the engine's DEFAULT LOCAL usage sink so a self-hoster records token usage
    # into `usage_events` (the SAME table the managed meter reads — ONE metering foundation). GUARDED
    # (`get_sink() is None` inside install_default_usage_sink): managed installs its OWN tenant-attributed
    # sink at create_managed_app step 4, BEFORE this create_app call, so this is a NO-OP under managed and
    # its sink always wins. This makes the engine RECORD usage by default (a deliberate new feature) —
    # `usage_listening()` then True flips the streamed-answer path to request+emit token usage; the engine
    # still boots standalone and the pooled tenant wall is off in OSS as before.
    from stoa.usage_sink import install_default_usage_sink
    install_default_usage_sink(session_factory)

    # Security response headers + /api no-store, auth-modes only (out of the live auth red-team).
    # Guarded on auth_mode so the default single-user path (none) stays byte-identical: in none-mode
    # this middleware is NOT registered at all — no extra headers, no Server override, no Cache-Control.
    if settings.auth_mode != "none":
        _install_security_headers(app, settings.csp_connect_src_extra)

    # Per-IP rate limiter for the auth/OAuth surfaces. Built ALWAYS (cheap — a few token
    # buckets); the middleware + the /login dep decide whether to ENFORCE (both no-op when disabled).
    from stoa.auth.ratelimit import RateLimiter
    app.state.rate_limiter = RateLimiter(settings)
    # Enforce on the root-hosted AS endpoints ONLY when rate limiting is enabled AND the AS is active
    # (those root routes only exist then). Guarded so none-mode + AS-off paths get NO extra middleware.
    from stoa.oauth.config import oauth_as_active
    if settings.ratelimit_enabled and oauth_as_active(settings):
        _install_rate_limit(app, settings)

    app.state.session_store = SessionStore(
        idle_seconds=settings.auth_session_idle_seconds,
        absolute_seconds=settings.auth_session_absolute_seconds)
    if settings.auth_mode == "oidc":
        from starlette.middleware.sessions import SessionMiddleware
        app.add_middleware(SessionMiddleware, secret_key=settings.auth_session_secret,
                           https_only=True, same_site="lax")

    # Any provider-call failure that escapes a route (e.g. a bad per-brain model on the blocking
    # /ask path, or a pre-stream retrieve()) becomes a clean 502 carrying the typed, actionable
    # message — never a raw 500 stack trace. ProviderError messages are already user-facing.
    from fastapi import Request
    from fastapi.responses import JSONResponse

    from stoa.providers.errors import ProviderError

    @app.exception_handler(ProviderError)
    async def _provider_error_handler(_request: Request, exc: ProviderError) -> JSONResponse:
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    # A pre-call spend-gate rejection: a hard cap was hit BEFORE the model was called,
    # so no provider was reached — this is NOT a 502 (that means "the provider failed"). Map it to
    # 402 Payment Required, whose exact HTTP semantics are "the request can't proceed until a
    # spend/quota condition is resolved" — the honest signal for "you're over your cap". The message
    # is user-facing + actionable (from the installed gate). Inert by default: with no gate installed
    # SpendExceeded is never raised, so this handler is never reached (byte-identical default path).
    from stoa.api.spend import SpendExceeded

    @app.exception_handler(SpendExceeded)
    async def _spend_exceeded_handler(_request: Request, exc: SpendExceeded) -> JSONResponse:
        return JSONResponse(status_code=402, content={"detail": str(exc)})

    # A retrieval partition that can NEVER answer as-configured: a per-owner partition
    # whose owning tenant has no usable embedder key, re-raised by _run_partitions for the lone-brain
    # case (fail loud — a keyless brain must not masquerade as an empty one). Map it to 502 (Bad
    # Gateway) — the SAME status as its synthesis-path sibling `ProviderConfigError` (a ProviderError):
    # both are the identical "no embedder/provider key configured" misconfiguration, so the retrieval
    # and synthesis paths must return a CONSISTENT status, not a bare 500 on one and a clean 502 on the
    # other. We prepend a user-facing, actionable lead so a shared-brain querier learns the owner (not
    # they) must configure a key. Inert by default: the engine never raises PartitionConfigError (its
    # single INLINE partition path never enters _run_partitions), so this handler is never reached
    # (byte-identical default path).
    from stoa.retrieval.pipeline import PartitionConfigError

    @app.exception_handler(PartitionConfigError)
    async def _partition_config_error_handler(
            _request: Request, exc: PartitionConfigError) -> JSONResponse:
        return JSONResponse(status_code=502, content={
            "detail": f"This brain's owner has not configured an embedder key, so its knowledge "
                      f"cannot be searched. Ask the owner to add a provider key. ({exc})"})

    # Frontend runs on a separate dev origin; allow it. Only wildcard when auth is off —
    # credentialed cookies (auth on) can't use a wildcard origin, so tighten to same-origin.
    _base_origins = ["*"] if settings.auth_mode == "none" else []
    # The config-driven, GENERIC cross-origin allowlist (STOA_CORS_ALLOWED_ORIGINS; off by default →
    # byte-identical). Each entry is an EXACT origin; a literal "*" from config is NOT honored (only
    # none-mode opens CORS), so this can only ever ADD explicit, credentialed origins — never widen to
    # all. De-duped, order-stable.
    _explicit = [o.strip() for o in settings.cors_allowed_origins.split(",")
                 if o.strip() and o.strip() != "*"]
    _cors_origins = list(dict.fromkeys([*_base_origins, *_explicit]))
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,          # same-origin only when auth is on (cookies need it)
        # allow_credentials only when there's a real, EXPLICIT (non-empty, non-wildcard) allowlist to
        # pair it with. All cases stay byte-identical to before when the allowlist is unset:
        #   - auth mode, no config: allowlist is [] (same-origin only) → False. This kills the red-team's
        #     dangling Access-Control-Allow-Credentials: true that rode responses carrying NO
        #     Access-Control-Allow-Origin (the old `auth_mode != "none"` == True was the bug).
        #   - none mode, no config: allowlist is ["*"]; the CORS spec forbids credentials with a wildcard
        #     origin, and Starlette flipping credentials on with "*" makes it reflect the caller's origin
        #     + emit allow-credentials: true — a behavior change. Stays False to keep none-mode
        #     byte-identical. Hence the explicit `"*" not in` guard.
        #   - an EXPLICIT config allowlist (no "*") → True, so the trusted first-party origin can send its
        #     session cookie. Scoped to those exact origins only (Starlette reflects only a listed origin).
        allow_credentials=bool(_explicit) and "*" not in _cors_origins,
        allow_methods=["*"], allow_headers=["*"],
    )

    # Injected middleware, added on top of the engine's auth-gated stack. Empty by
    # default -> the default middleware chain is byte-identical.
    for _mw in extra_middleware:
        app.add_middleware(_mw)

    from fastapi import Depends

    from stoa.api.routes import auth as auth_routes
    from stoa.api.routes import oauth as oauth_routes
    from stoa.auth.csrf import csrf_protect
    from stoa.auth.deps import require_authenticated

    api = APIRouter(prefix="/api")
    # PUBLIC routers — reachable unauthenticated by design (login must work before there's a
    # credential, and health is a liveness probe). The auth router mixes public endpoints
    # (config/login/callback) with protected ones (/me, /tokens, grants); the protected ones carry
    # their own per-route current_identity dep, so the router as a whole stays un-guarded here.
    api.include_router(auth_routes.router)
    api.include_router(health.router)
    # PROTECTED routers — carry the systemic fail-closed net (Finding C) AND the CSRF guard.
    # require_authenticated funnels through current_identity, so in a non-none mode a route that
    # forgets its own auth dep is still 401 without a credential; none-mode resolves the implicit
    # owner (byte-identical no-op). csrf_protect then rejects any cookie-authed state-changing request
    # that lacks a same-origin Origin/Referer + the session's synchronizer token — the bearer/PAT and
    # none-mode paths are no-ops, so the CLI and the local single-user path are unaffected. Order is
    # authn first, then csrf: both are independent deps in the list (they don't share state), so they
    # coexist cleanly — a request with no credential 401s before CSRF is even consulted.
    guard = [Depends(require_authenticated), Depends(csrf_protect)]
    api.include_router(brains.router, dependencies=guard)
    api.include_router(ingest.router, dependencies=guard)
    api.include_router(chat.router, dependencies=guard)
    # Conversation CRUD for the threads-history sidebar. Owner/scope-guarded +
    # thread-private (each route funnels through require_brain/authorize_brain + an owner_id filter).
    api.include_router(conversations.router, dependencies=guard)
    api.include_router(maintenance.router, dependencies=guard)
    api.include_router(pages.router, dependencies=guard)
    # Knowledge-graph exploration: the concepts gallery + interactive graph. Read-only,
    # visibility-scoped like the other protected routers (require_authenticated + csrf_protect +
    # each route's own require_brain("read") → authorize_brain).
    api.include_router(graph.router, dependencies=guard)
    api.include_router(library.router, dependencies=guard)  # search + favorites
    # The TOKEN-based self-host usage view (GET /usage) — instance-level, owner-gated
    # (none-mode implicit owner passes → byte-identical solo self-hoster). It reads `usage_events` (the
    # engine now records token usage via the default local sink) through the SAME shared price map the
    # managed account meter uses. Surfaced in the Settings "Usage" section via the shared UsageMeter.
    api.include_router(usage.router, dependencies=guard)
    api.include_router(onboarding.router, dependencies=guard)  # first-run onboarding state
    api.include_router(settings_routes.router, dependencies=guard)
    # The in-app OAuth consent flow: consent details/approve/deny + connected-apps.
    # Guarded like the other protected routers (require_authenticated + csrf_protect); the routes
    # ALSO carry their own current_identity/csrf_protect deps (defense in depth — see oauth.py).
    api.include_router(oauth_routes.router, dependencies=guard)
    app.include_router(api)
    # RFC 9728 discovery route(s) at the ORIGIN ROOT (auth modes only; empty list in none-mode).
    # Registered on the parent app — not the mounted sub-app — so /.well-known/oauth-protected-
    # resource/mcp resolves at the origin, matching the URL FastMCP advertises. Added BEFORE the SPA
    # catch-all so it isn't shadowed (the catch-all's guard also lets /.well-known/* fall through).
    for _route in _mcp_discovery_routes:
        app.router.routes.append(_route)
    # OAuth 2.1 AS routes at the ORIGIN ROOT (auth-server path only; empty otherwise). The provider
    # handle is stashed on app.state so the in-app consent flow can reach the same stash +
    # code-minting the /authorize broker uses. Added BEFORE the SPA catch-all (whose guard is
    # extended below to let authorize/token/register/revoke fall through so they aren't masked).
    app.state.oauth_provider = getattr(_mcp, "_stoa_oauth_provider", None)
    for _route in _mcp_as_routes:
        app.router.routes.append(_route)
    # Mount the MCP Streamable-HTTP transport at /mcp BEFORE the SPA catch-all so the sub-app takes
    # routing precedence. streamable_http_path="/" makes the transport endpoint land at exactly /mcp.
    # _mount_spa's guard is extended to let /mcp and /.well-known/* fall through (the catch-all is a
    # GET; MCP is POST, and a discovery GET must not be masked as the SPA shell). We mount the SAME
    # sub-app instance whose baked AS routes were stripped above.
    #
    # LIVE-BUG FIX (real clients couldn't connect): a Mount at "/mcp" matches "/mcp/…" but NOT the
    # bare "/mcp" (Starlette compiles it to `^/mcp/(?P<path>.*)$`), and on a built-SPA deploy the
    # GET-only SPA catch-all shadows the Router's slash-redirect — so a client POSTing the ADVERTISED
    # no-slash `<base>/mcp` gets 405, not the transport. Register a bare-path route (dispatching into
    # the SAME sub-app with the scope the Mount builds for "/mcp/") BEFORE the mount + catch-all so
    # BOTH `/mcp` and `/mcp/` reach the identical auth + Host-check + transport stack, no redirect for
    # the client to (mis)follow. Audience binding is untouched — tokens still target `<base>/mcp`.
    app.router.routes.append(bare_mcp_route(_mcp_sub_app))
    app.mount("/mcp", _mcp_sub_app)
    # Injected routers, included BEFORE the SPA catch-all so the GET `/{full_path}`
    # shell can't shadow them. The engine's own mount order above (bare /mcp -> /mcp mount) is
    # unchanged. Empty by default -> no behavior change.
    for _extra_router in extra_routers:
        app.include_router(_extra_router)
    _mount_spa(app, settings.static_dir)
    return app


def _build_csp(connect_src_extra: str = "") -> str:
    """The BALANCED Content-Security-Policy for the auth-enabled instance (from the auth red-team).

    connect-src is 'self' only: the SPA calls same-origin /api exclusively, and the Cognito login
    redirect is a TOP-LEVEL browser NAVIGATION (a 302 from /api/auth/login to the hosted-UI host),
    NOT a fetch/XHR/form-POST from our origin — top-level navigations are governed by neither
    connect-src nor form-action, so no Cognito host needs listing here. (The issuer host lives at
    cognito-idp.<region>.amazonaws.com/... while the hosted UI the browser actually visits is a
    DIFFERENT host, <prefix>.auth.<region>.amazoncognito.com — but since neither is reached via a
    restricted fetch/form, we don't derive or hardcode either into the policy.)

    style-src carries 'unsafe-inline' because framer-motion / `motion/react` injects inline style
    attributes; scripts are all external bundles, so script-src stays 'self' with NO unsafe-inline
    and NO unsafe-eval (the one place a loosening would actually matter for XSS).

    `connect_src_extra` (from the config seam, default empty → byte-identical to the historical policy)
    is a space- or comma-separated list of origins appended to the `connect-src` directive ONLY — it
    never touches script-src/default-src/object-src or any other directive. So a config-driven deploy
    can let this engine's first-party UI fetch a specific additional origin from the browser WITHOUT
    weakening the XSS-relevant directives; with it empty the string below is unchanged to the byte."""
    extra = " ".join(tok for tok in connect_src_extra.replace(",", " ").split() if tok)
    connect_src = "connect-src 'self'" + (f" {extra}" if extra else "")
    return (
        f"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        f"img-src 'self' data: blob:; font-src 'self' data:; {connect_src}; "
        f"frame-ancestors 'none'; base-uri 'self'; object-src 'none'"
    )


def _install_security_headers(app: FastAPI, connect_src_extra: str = "") -> None:
    """Register the auth-mode-only security-header middleware (never called in none-mode, so the
    default single-user path is byte-identical). Stamps the standard hardening headers on EVERY
    response, and Cache-Control: no-store on /api/* responses so a future CloudFront cache-policy
    broadening can't cache an authenticated response and serve it to another user (static SPA assets
    under /assets and the SPA shell are NOT under /api and keep default caching)."""
    csp = _build_csp(connect_src_extra)
    api_prefix = "/api/"

    @app.middleware("http")
    async def _security_headers(request, call_next):  # noqa: ANN001, ANN202 — Starlette middleware
        # NOTE: an UNHANDLED 500 (an exception that escapes a route) bypasses these headers by
        # design — the exception propagates out of `call_next` before we touch `response.headers`,
        # so the framework's raw crash page carries none of them. That's accepted for this demo: all
        # AUTH-RELEVANT error responses ARE covered — 401/403/404 are HTTPExceptions (real Responses
        # that flow through here) and provider failures become the ProviderError→502 JSONResponse
        # (also through here). Hardening a bare crash page would need a pure-ASGI rewrite,
        # disproportionate here.
        response = await call_next(request)
        h = response.headers
        h["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains; preload"
        h["X-Content-Type-Options"] = "nosniff"
        h["X-Frame-Options"] = "DENY"
        h["Referrer-Policy"] = "strict-origin-when-cross-origin"
        h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        h["Content-Security-Policy"] = csp
        # Neutralize the uvicorn Server banner (recon surface) with a neutral constant.
        h["Server"] = "stoa"
        # No-store on the API surface only (see docstring). request.url.path is already normalized.
        if request.url.path.startswith(api_prefix):
            h["Cache-Control"] = "no-store"
        return response


def _install_rate_limit(app: FastAPI, settings) -> None:  # noqa: ANN001 — stoa.config.Settings
    """Register the rate-limit middleware for the ROOT-hosted OAuth AS endpoints.

    Only called when rate limiting is enabled AND the AS is active (its root routes only exist then),
    so none-mode / AS-off paths never see this middleware. It maps EXACTLY the AS root paths to a
    surface and 429s an exhausted bucket BEFORE calling the handler; every other path (SPA, /api,
    /mcp, discovery) passes straight through untouched. The stoa-owned /api/auth/login route carries
    its own Depends(rate_limit("login")) instead (a Starlette middleware can't cheaply distinguish it
    from other /api traffic, and a FastAPI dep is the right seam there). Keying scope (aggregate cap
    behind the ALB, not true per-IP) is documented in stoa/auth/ratelimit.py."""
    from fastapi.responses import JSONResponse

    from stoa.auth.ratelimit import _SURFACES, client_key

    # request.url.path is normalized; match the EXACT root AS paths only — never /mcp, /api, the SPA.
    _path_to_surface = {"/register": "register", "/token": "token", "/authorize": "authorize"}
    # Fail fast at construction on a typo'd surface (mirrors the rate_limit() dep guard) — a bad name
    # would otherwise silently disable limiting on that path (check() fails open at runtime).
    assert all(s in _SURFACES for s in _path_to_surface.values()), "unknown rate-limit surface in map"
    retry_after = str(settings.ratelimit_retry_after_seconds)

    @app.middleware("http")
    async def _rate_limit(request, call_next):  # noqa: ANN001, ANN202 — Starlette middleware
        surface = _path_to_surface.get(request.url.path)
        if surface is not None:
            limiter = request.app.state.rate_limiter
            if not limiter.check(surface, client_key(request)):
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Too many requests."},
                    headers={"Retry-After": retry_after},
                )
        return await call_next(request)


def _mount_spa(app: FastAPI, static_dir: str | None) -> None:
    """Serve the built SPA at '/', with a catch-all so client-side routes return index.html.
    No-op when static_dir is unset/missing (dev/test run API-only)."""
    from pathlib import Path

    from fastapi import HTTPException
    from fastapi.responses import FileResponse

    if not static_dir:
        return
    root = Path(static_dir).resolve()
    if not root.is_dir():
        return
    index = root / "index.html"

    @app.get("/{full_path:path}")
    def spa(full_path: str):  # noqa: ANN202 — FastAPI route
        # API routes are registered before this catch-all, so a matched /api/* never reaches
        # here. An UNmatched /api/* must 404 (not be masked as the SPA shell). Match only the
        # exact "api" path or the "api/" prefix — a client route merely starting with the
        # letters "api" (e.g. /apidocs) must still fall through to the SPA shell.
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404)
        # Same guard for the MCP mount + its RFC 9728 discovery doc. The /mcp sub-app takes routing
        # precedence for its own paths, but a GET to /mcp or an UNMATCHED /.well-known/* (e.g. in
        # none-mode, where no discovery route exists) must 404 here — never be masked as the SPA
        # shell. Match exactly "mcp"/"mcp/*" and any ".well-known/*" (mirrors the "api" guard so a
        # client route merely starting with "mcp"/".well-known" letters still reaches the SPA).
        if (full_path == "mcp" or full_path.startswith("mcp/")
                or full_path.startswith(".well-known/")):
            raise HTTPException(status_code=404)
        # Same guard for the OAuth 2.1 AS endpoints lifted to the origin root. Those
        # routes are registered before this catch-all so a real POST reaches them; but a bare GET to
        # an AS path when the AS is OFF (no route registered) must 404 here, never be masked as the
        # SPA shell. Exact-match only (mirrors the "api"/"mcp" guards): a client route merely
        # starting with these letters (e.g. /authorizations) still reaches the SPA shell.
        if full_path in ("authorize", "token", "register", "revoke"):
            raise HTTPException(status_code=404)
        # Resolve and confirm the candidate stays inside root: Starlette decodes percent-escapes
        # into full_path but does NOT normalize "..", so a real file outside root could otherwise
        # be served (path traversal). Anything escaping the root falls through to the SPA shell.
        candidate = (root / full_path).resolve()
        if full_path and candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate)
        return FileResponse(index)
