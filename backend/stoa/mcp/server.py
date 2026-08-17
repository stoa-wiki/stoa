from __future__ import annotations

import json
from urllib.parse import urlsplit

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from stoa.config import Settings
from stoa.origins import origin_of as _origin_from  # shared origin extractor (kept-name alias)
# Module-level (NOT lazy) on purpose: `from __future__ import annotations` makes the tool return
# annotations (e.g. `tools.ListBrainsResult`) strings that FastMCP evaluates at @mcp.tool
# registration via inspect.signature(func, eval_str=True) against MODULE globals — a lazy/local
# import would raise InvalidSignature. The body-only imports below stay lazy.
from stoa.mcp import tools

_READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
_WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)


# Per-caller MCP LLM-resolver seam. Default None = single-user / self-host byte-identical: stoa_ask uses
# the build-time provider for every caller. An external deployment layer can install a resolver that
# builds a per-CALLER provider from that caller's OWN keys (resolved per request rather than closed over
# at build time), so synthesis answers under the caller's credentials. Mirrors stoa.api.spend's
# set_spend_gate: a single process-global, inert until set, cleared with None.
_mcp_llm_resolver = None  # type: ignore[var-annotated]


def set_mcp_llm_resolver(fn) -> None:
    """Install (or clear with None) the process-global per-caller MCP LLM resolver: `(Identity) -> LLMProvider`."""
    global _mcp_llm_resolver
    _mcp_llm_resolver = fn


def get_mcp_llm_resolver():
    """The installed MCP LLM resolver, or None (default build-time-provider path)."""
    return _mcp_llm_resolver


def build_mcp_server(*, settings: Settings, session_factory, providers,
                     with_http_auth: bool = False, llm_resolver=None) -> FastMCP:
    """Construct the stoa MCP server + register the lean-5 tool surface. `session_factory` and
    `providers` are the runtime handles the tools close over; they're None only in surface-shape
    tests. Real tool bodies are wired in separately.

    `llm_resolver` is the per-call credential seam: a callable taking the
    authenticated caller's Identity and returning the LLMProvider to use FOR THAT CALL. Default
    (None) => a resolver that always returns the boot-time `providers["llm"]`, so single-user /
    self-host stdio stays byte-identical. An external layer can inject a resolver that builds a
    per-tenant LLM from that tenant's BYO keys so stoa_ask
    answers under the CALLER's keys, resolved per request rather than closed over at build time.

    `with_http_auth` wires the SDK's HTTP-transport auth: a StoaTokenVerifier that
    validates a stoa PAT bearer, plus AuthSettings that make FastMCP serve the RFC 9728
    protected-resource-metadata doc so a client can discover how to authenticate. It is a no-op
    when auth_mode == "none" (local stdio / single-user HTTP): the server stays byte-identical to
    the unauthenticated path — the mount happens in every mode, only the auth wrapping is
    conditional. Per-tool authorization lives in authorize_brain, not in OAuth scopes, so
    required_scopes is empty by design."""
    # Per-call LLM resolver. Default: return the boot-time provider for every caller
    # (byte-identical to closing over providers["llm"] as before). An external layer overrides it to
    # return a per-tenant LLM built from the caller's BYO keys.
    if llm_resolver is None:
        def llm_resolver(_ident):  # noqa: ANN001 — Identity of the authenticated caller
            # Prefer an installed process-global resolver (a per-caller provider built from the caller's
            # own keys); else the boot-time provider (byte-identical single-user / self-host default).
            installed = get_mcp_llm_resolver()
            if installed is not None:
                return installed(_ident)
            return providers["llm"]

    # streamable_http_path="/" puts the transport at the ROOT of the sub-app, so mounting it under
    # /mcp on the parent (create_app) serves the endpoint at exactly /mcp — not the double-prefixed
    # /mcp/mcp that the SDK's default ("/mcp") would produce under a mount. Harmless for stdio.
    kwargs: dict = {"json_response": True, "streamable_http_path": "/"}
    # MCP transport-security (DNS-rebinding) Host/Origin allowlist. The SDK auto-enables a
    # LOCALHOST-ONLY allowlist by default (host defaults to 127.0.0.1), which 421s behind a proxy/CDN
    # that forwards a non-localhost Host (CloudFront->ALB). We override it ONLY when mcp_allowed_hosts
    # is set: empty (local dev / stdio) keeps the SDK's safe localhost-only default byte-for-byte.
    _mcp_hosts = [h.strip() for h in settings.mcp_allowed_hosts.split(",") if h.strip()]
    if _mcp_hosts:
        from mcp.server.transport_security import TransportSecuritySettings
        if "*" in _mcp_hosts:
            # Explicit escape hatch: a bare `*` ANYWHERE in the list disables the check (wildcard-wins
            # allowlist semantics — an operator who wrote a bare `*` intends allow-all). Must be a
            # bare `*`, not "base:*": the SDK's _validate_host treats a LITERAL `*` in allowed_hosts as
            # an exact-match string (only ":*"-suffixed entries wildcard), so an allowlist merely
            # CONTAINING `*` would match nothing and 421 every request. Turn the redundant Host check
            # OFF instead. Acceptable ONLY because the
            # deployed endpoint is already gated by CloudFront's X-Origin-Verify secret + the ALB SG
            # (CloudFront-prefix-list only) + PAT auth — those three layers are the real access
            # control, so the SDK's Host check adds nothing here. Avoids brittly matching whatever
            # exact forwarded Host CloudFront/ALB presents.
            kwargs["transport_security"] = TransportSecuritySettings(
                enable_dns_rebinding_protection=False)
        else:
            # Keep protection ON with an explicit allowlist. Derive http+https origins for each host
            # so the SDK's companion Origin check also accepts requests from those hosts (a "base:*"
            # port-wildcard host yields "http://base:*"/"https://base:*", matching the SDK's syntax).
            origins = [f"{scheme}://{h}" for h in _mcp_hosts for scheme in ("http", "https")]
            kwargs["transport_security"] = TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=_mcp_hosts,
                allowed_origins=origins,
            )
    _oauth_provider = None
    if with_http_auth and settings.auth_mode != "none":
        from mcp.server.auth.settings import AuthSettings
        from pydantic import AnyHttpUrl

        from stoa.oauth.config import oauth_as_active
        # The base only shapes the ADVERTISED discovery URLs, not enforcement. Prefer the explicit
        # public origin (set behind a proxy/CDN), else the OIDC redirect's origin (it already
        # encodes the public scheme://host), else the local default.
        base = (settings.auth_public_origin
                or _origin_from(settings.auth_oidc_redirect_url)
                or "http://localhost:8000")
        resource_url = f"{base.rstrip('/')}/mcp"
        if oauth_as_active(settings):
            # AS-active path: stoa runs its OWN OAuth 2.1 authorization server. The SDK
            # derives its RS token verifier from the provider (ProviderTokenVerifier →
            # provider.load_access_token), so token_verifier and auth_server_provider are MUTUALLY
            # EXCLUSIVE — pass only the provider. The provider's load_access_token enforces the RFC
            # 8707 audience binding (expected_resource) so a token minted for another RS is rejected.
            from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions

            from stoa.oauth.consent import ConsentStash
            from stoa.oauth.provider import SUPPORTED_SCOPES, StoaOAuthProvider
            _oauth_provider = StoaOAuthProvider(
                session_factory=session_factory, settings=settings,
                stash=ConsentStash(ttl_seconds=settings.oauth_code_ttl),
                expected_resource=resource_url)
            kwargs["auth_server_provider"] = _oauth_provider
            kwargs["auth"] = AuthSettings(
                issuer_url=AnyHttpUrl(base),
                resource_server_url=AnyHttpUrl(resource_url),
                required_scopes=[],                     # per-tool authz is in authorize_brain, not scopes
                client_registration_options=ClientRegistrationOptions(
                    # LIVE-BUG FIX (ChatGPT/Claude.ai): valid_scopes AND default_scopes both come from
                    # the provider's SUPPORTED_SCOPES so they can't drift. default_scopes is the layer
                    # that actually decides the no-scope case: the SDK RegistrationHandler applies it
                    # when a DCR client sends NO `scope` field (scope is None) BEFORE register_client
                    # is ever called. Defaulting to only "read" (the old value) meant a no-scope
                    # client was registered read-only, so its later /authorize?scope=read+write was
                    # rejected invalid_scope ("not registered with scope write") instead of reaching
                    # consent. Defaulting to the FULL supported set lets a no-scope client REQUEST up
                    # to read+write; least privilege is still enforced at consent + authorize_brain.
                    # A client that DOES send an explicit narrower scope (e.g. "read") keeps it —
                    # this branch only fires when scope is absent.
                    enabled=settings.oauth_dcr_open,
                    valid_scopes=SUPPORTED_SCOPES.split(),
                    default_scopes=SUPPORTED_SCOPES.split()),
                revocation_options=RevocationOptions(enabled=True),
            )
        else:
            # RS-only path (AS off): validate a stoa PAT / externally-issued OAuth access token
            # as a bearer. StoaTokenVerifier rejects a refresh-as-bearer and enforces the audience
            # binding for oauth_access tokens (PINNED). Byte-identical to the shipped path otherwise.
            from stoa.mcp.auth import StoaTokenVerifier
            kwargs["token_verifier"] = StoaTokenVerifier(
                session_factory=session_factory, resource_url=resource_url)
            kwargs["auth"] = AuthSettings(
                issuer_url=AnyHttpUrl(base),           # no separate AS → self (Layer 1.5)
                resource_server_url=AnyHttpUrl(resource_url),
                required_scopes=[],                     # per-tool authz is in authorize_brain, not scopes
            )
    mcp = FastMCP("stoa", **kwargs)
    # A handle the parent app (create_app) reaches to lift the AS routes to the origin root. None
    # unless the auth-server path is active (RS-only / none-mode leave it None).
    mcp._stoa_oauth_provider = _oauth_provider

    from stoa.db import session_scope
    from stoa.mcp.auth import identity_and_request_for, MCPAuthError
    from stoa.mcp.errors import MCPToolError

    def _bearer_from_context() -> str | None:
        """The raw PAT for the CURRENT request on the mounted HTTP transport, else None (stdio).
        On HTTP, FastMCP's TokenVerifier (StoaTokenVerifier) has already validated the bearer and
        stored the resulting AccessToken in a contextvar; get_access_token() returns it, and our
        verifier set AccessToken.token = the raw PAT. On stdio there is no auth context → None →
        none-mode implicit owner."""
        from mcp.server.auth.middleware.auth_context import get_access_token
        tok = get_access_token()
        return tok.token if tok is not None else None

    @mcp.tool(name="stoa_ask", annotations=_READ,
              description="Ask a question about your brain's knowledge. Returns a cited, "
                          "synthesized answer, plus a `sources[]` block whose entries carry a "
                          "resolvable `stoa_url` deep-link (render as a 'view in stoa' link) and "
                          "an optional gap-note. Use this for almost any question.")
    def stoa_ask(question: str, brain: str | None = None,
                 detail: str = "concise", include_trace: bool = False) -> tools.AskResult:
        # `detail` is accepted for a stable tool contract; concise/full trimming lands when
        # answer() surfaces quotes — no-op today (tracked for a follow-up). Do NOT assume it filters.
        # `include_trace` (opt-in) adds the "how stoa found this" retrieval trace; off by
        # default so the common path stays lean.
        with session_scope(session_factory) as session:
            try:
                ident, req = identity_and_request_for(settings, session,
                                                      bearer=_bearer_from_context())
            except MCPAuthError as e:
                raise MCPToolError(str(e))
            # Resolve the LLM PER-CALL from the authenticated caller. Default
            # resolver returns the boot-time provider (byte-identical); an external layer returns a
            # per-tenant LLM built from that caller's BYO keys.
            return tools.ask_tool(session=session, settings=settings, llm=llm_resolver(ident),
                                  ident=ident, question=question, brain=brain, request=req,
                                  include_trace=include_trace)

    @mcp.tool(name="stoa_list_brains", annotations=_READ,
              description="List the brains you can access (name + id).")
    def stoa_list_brains() -> tools.ListBrainsResult:
        with session_scope(session_factory) as session:
            try:
                ident, req = identity_and_request_for(settings, session,
                                                      bearer=_bearer_from_context())
            except MCPAuthError as e:
                raise MCPToolError(str(e))
            # Thread the request-shim so list_brains_tool can confine a brain-scoped PAT to
            # its one brain on the listing (the MCP twin of the fixed GET /brains leak).
            return tools.list_brains_tool(session=session, ident=ident, request=req)

    @mcp.tool(name="stoa_lookup_entity", annotations=_READ,
              description="Look up one entity in a brain: its claims and relationships as "
                          "structured facts. Use detail='full' for superseded history + more links.")
    def stoa_lookup_entity(name: str, brain: str | None = None,
                           detail: str = "concise") -> tools.LookupEntityResult:
        with session_scope(session_factory) as session:
            try:
                ident, req = identity_and_request_for(settings, session,
                                                      bearer=_bearer_from_context())
            except MCPAuthError as e:
                raise MCPToolError(str(e))
            return tools.lookup_entity_tool(session=session, ident=ident, name=name,
                                            brain=brain, request=req, detail=detail)

    @mcp.tool(name="stoa_ingest_document", annotations=_WRITE, structured_output=False,
              description=(
                  "Add a document to a brain. Staged for your review unless the brain opts into "
                  "auto-write. Returns a job id to poll with stoa_ingest_status.\n\n"
                  "BEST WAY — point at a file: pass `path` = the file's path on THIS machine (PDF, "
                  "Word, markdown, text…). When stoa runs locally (stdio) it reads the file directly "
                  "— any size, nothing pasted. When stoa is remote, it returns a one-click upload link "
                  "(the user finishes in their browser) — do NOT read or convert the file yourself; "
                  "just relay the returned message so stoa processes the original with full fidelity.\n"
                  "OR pass `content` = document TEXT you already have (any client, local or remote).\n"
                  "`file_uri` is an advanced internal storage key, NOT a filesystem path — leave it unset."
              ))
    def stoa_ingest_document(path: str | None = None, content: str | None = None,
                             file_uri: str | None = None, title: str | None = None,
                             brain: str | None = None, source_note: str | None = None
                             ) -> "tools.IngestAccepted | tools.IngestUploadInstruction":
        """Ingest a document into a brain, topology-adaptively.

        Args:
            path: The file's path on THIS machine — the best input. Local (stdio) stoa reads it off
                disk directly (any size, nothing pasted); remote (HTTP) stoa returns a credential-free
                one-click upload link for the user (it never reads its own disk for a network caller,
                and never asks you to handle a token or convert the file yourself).
            content: The document TEXT, if you already have it — works on any client, local or remote.
            file_uri: ADVANCED — an internal stoa StorageProvider key (NOT a local filesystem path and
                NOT a file:// URL). Ordinary agents should leave this unset and use `path` or `content`.
            title: Optional human title for the source (defaults to a generic name).
            brain: Brain name or id; omit if you have a single brain.
            source_note: Optional note describing what this source is.
        """
        with session_scope(session_factory) as session:
            try:
                ident, req = identity_and_request_for(settings, session,
                                                      bearer=_bearer_from_context())
            except MCPAuthError as e:
                raise MCPToolError(str(e))
            return tools.ingest_document_tool(
                session=session, settings=settings, providers=providers,
                session_factory=session_factory, ident=ident, content=content, file_uri=file_uri,
                path=path, title=title, brain=brain, source_note=source_note, request=req)

    @mcp.tool(name="stoa_ingest_status", annotations=_READ,
              description="Check an ingest job: status, stage, whether it awaits your review, errors.")
    def stoa_ingest_status(job_id: str, brain: str | None = None) -> tools.IngestStatus:
        with session_scope(session_factory) as session:
            try:
                ident, req = identity_and_request_for(settings, session,
                                                      bearer=_bearer_from_context())
            except MCPAuthError as e:
                raise MCPToolError(str(e))
            return tools.ingest_status_tool(session=session, ident=ident, job_id=job_id,
                                            brain=brain, request=req)

    return mcp


def protected_resource_routes(mcp: FastMCP) -> list:
    """The RFC 9728 protected-resource-metadata route(s) this server serves, for hosting at the
    ORIGIN ROOT of the parent app (create_app), NOT under the /mcp mount.

    Why re-host at the root: RFC 9728 §3.1 places the discovery doc at
    /.well-known/oauth-protected-resource/<resource-path> on the resource's ORIGIN, and that is
    exactly the URL FastMCP advertises in its 401 WWW-Authenticate `resource_metadata` header. But
    the SDK builds those routes INSIDE its streamable app assuming it's served at the origin root;
    mounting that app under /mcp would push the route to /mcp/.well-known/... — a location no client
    looks at. So create_app lifts these routes onto the parent app at the root, where the advertised
    URL actually resolves.

    Returns [] when auth is off (no AuthSettings → nothing to advertise, correct: there is no
    protected resource to discover). The transport `/` route is intentionally excluded — that one
    IS served by the mounted sub-app under /mcp.

    LIVE-BUG FIX (RFC 8414 §3.3 cross-match; ChatGPT blocker): the SDK builds the metadata's
    `authorization_servers[0]` from the same slashed AnyHttpUrl issuer, so a strict client cross-
    checks the RS `authorization_servers` entry against the AS `issuer` and rejects a trailing-slash
    mismatch. We rebuild the RS route from the SDK's OWN primitives, then serve a HAND-PATCHED JSON
    dict that strips the host-only trailing slash off each authorization_servers entry (pydantic re-
    normalizes any slashless AnyHttpUrl, so the strip MUST happen in the served bytes). `resource`
    keeps its real path (/mcp) untouched — only host-only slashes are stripped, and the served bytes
    are otherwise byte-identical to the SDK's PydanticJSONResponse."""
    if not (mcp.settings.auth and mcp.settings.auth.resource_server_url):
        return []
    from mcp.server.auth.routes import (
        build_resource_metadata_url, cors_middleware)
    from mcp.shared.auth import ProtectedResourceMetadata
    from starlette.responses import Response
    from starlette.routing import Route
    metadata = ProtectedResourceMetadata(
        resource=mcp.settings.auth.resource_server_url,
        authorization_servers=[mcp.settings.auth.issuer_url],
        scopes_supported=mcp.settings.auth.required_scopes,
    )
    # Serialize EXACTLY as the SDK's PydanticJSONResponse does, then hand-patch ONLY the host-only
    # trailing slash on each authorization_servers entry (resource keeps its /mcp path).
    payload = json.loads(metadata.model_dump_json(exclude_none=True))
    payload["authorization_servers"] = [
        _strip_host_only_slash(a) for a in payload["authorization_servers"]]
    body = json.dumps(payload).encode("utf-8")
    # RFC 9728 §3.1 places the doc at /.well-known/oauth-protected-resource + resource path.
    well_known_path = urlsplit(str(build_resource_metadata_url(
        mcp.settings.auth.resource_server_url))).path

    async def _handle(_request) -> Response:
        return Response(content=body, media_type="application/json",
                        headers={"Cache-Control": "public, max-age=3600"})

    return [Route(well_known_path, endpoint=cors_middleware(_handle, ["GET", "OPTIONS"]),
                  methods=["GET", "OPTIONS"])]


# The origin-root AS endpoints the SDK's create_auth_routes emits (relative paths). The mounted /mcp
# sub-app ALSO bakes these in (FastMCP does this whenever auth_server_provider is set); we strip them
# from the sub-app and serve ONLY these root-lifted copies so an AS endpoint resolves at exactly one
# place — the public origin root the metadata advertises — and the /register copy is the coerced one.
#
# Derive the set from the SDK's OWN path constants (not hand-copied literals) so that if a future SDK
# renames an endpoint, the root-lift (create_auth_routes) and the sub-app bake move in lockstep with
# this strip set — otherwise a renamed path would silently escape the strip and reintroduce an
# un-coerced /mcp/<path>. The one exception is the AS-metadata well-known path, which the SDK inlines
# as a string literal in create_auth_routes (no exported constant as of this SDK), so we mirror that
# literal here with this note — revisit if the SDK later exports a constant for it.
def _as_route_paths() -> frozenset[str]:
    from mcp.server.auth.routes import (
        AUTHORIZATION_PATH, REGISTRATION_PATH, REVOCATION_PATH, TOKEN_PATH)
    return frozenset({
        "/.well-known/oauth-authorization-server",  # SDK-inlined literal (no exported constant)
        AUTHORIZATION_PATH, TOKEN_PATH, REGISTRATION_PATH, REVOCATION_PATH})


_AS_ROUTE_PATHS = _as_route_paths()


def _coerce_register_public_only(inner_asgi):
    """ASGI wrapper that forces DCR to register PUBLIC clients ONLY (PINNED, requirement D).

    Why this is security-critical: the SDK's ClientAuthenticator (at /token) verifies a request
    secret against the PLAINTEXT `client.client_secret` returned by get_client — but stoa stores
    only a hash and returns client_secret=None, so a CONFIDENTIAL client's secret would never be
    verified (the client would be effectively UNAUTHENTICATED). Rather than ship that hole, every
    DCR registration is forced to a public client (token_endpoint_auth_method="none") + PKCE
    (SDK-enforced regardless). Mutating the REQUEST body (not the response) means the SDK generates
    NO secret at all, so the 201 is honest — it never advertises a phantom secret the client can't use.

    Mechanism (ASGI level, not func(request)): the SDK's /register route.app is a CORSMiddleware ASGI
    app wrapping the RegistrationHandler, so we can't treat it as a plain function. Instead we sit in
    front of it: for a POST we buffer the request body, set token_endpoint_auth_method="none", fix
    Content-Length, and replay the mutated body to the inner app via a fresh `receive`. OPTIONS
    (CORS preflight, no body) and any non-POST pass straight through — CORS + the SDK handler + the
    201 shape all stay the SDK's."""
    import json

    from starlette.responses import JSONResponse

    async def _app(scope, receive, send):
        if scope.get("type") != "http" or scope.get("method") != "POST":
            await inner_asgi(scope, receive, send)
            return
        # Buffer the whole request body off the receive channel. A disconnect (client hangs up
        # mid-body) is NOT a shortcut past coercion (red-team M3): we record it as the trailing
        # receive to replay and fall through to the SAME coercion/clean-400 block below, so the SDK
        # handler sees an identically-coerced body no matter HOW the stream ended.
        body = b""
        trailing: dict | None = None
        more = True
        oversized = False
        while more:
            message = await receive()
            if message["type"] == "http.request":
                body += message.get("body", b"")
                more = message.get("more_body", False)
                if len(body) > _MAX_REGISTER_BODY:  # DoS bound (M4): stop buffering, reject below.
                    oversized = True
                    break
            else:  # http.disconnect — carry it as the trailing receive, then coerce like normal.
                trailing = message
                break
        if oversized:
            # Over the ceiling — short-circuit BEFORE json.loads (no unbounded parse of a huge body).
            # Same JSONResponse shape as the invalid-JSON 400 below (RFC 7591 invalid_client_metadata).
            await JSONResponse({"error": "invalid_client_metadata",
                                "error_description": "request body too large"},
                               status_code=400)(scope, _replay(body, trailing=trailing), send)
            return
        try:
            data = json.loads(body) if body else None
        # RecursionError (deeply-nested JSON) is NOT a ValueError/TypeError subclass, so it must be
        # named explicitly or it escapes → raw 500 + a cheap DoS on this unauthenticated endpoint
        # (red-team M4). Named tightly (not a bare Exception) so a genuine bug in this branch still
        # surfaces rather than being swallowed as a 400.
        except (ValueError, TypeError, RecursionError):
            data = _INVALID
        if data is _INVALID or data is None:
            # Not JSON (or empty). The SDK's handler would raise JSONDecodeError → 500; return a
            # clean RFC 7591 400 instead (resiliency: no raw crash at this boundary).
            await JSONResponse({"error": "invalid_client_metadata",
                                "error_description": "request body must be a JSON object"},
                               status_code=400)(scope, _replay(body, trailing=trailing), send)
            return
        if isinstance(data, dict):
            data["token_endpoint_auth_method"] = "none"  # PINNED: public client only.
            body = json.dumps(data).encode("utf-8")
        # else: valid JSON but not an object (e.g. a list) → forward unchanged; the SDK's
        # OAuthClientMetadata.model_validate raises ValidationError → its own clean 400.
        # Drop the stale Content-Length and set the mutated one so the handler reads the new bytes.
        headers = [(k, v) for (k, v) in scope.get("headers", []) if k.lower() != b"content-length"]
        headers.append((b"content-length", str(len(body)).encode("ascii")))
        new_scope = dict(scope)
        new_scope["headers"] = headers
        await inner_asgi(new_scope, _replay(body, trailing=trailing), send)

    return _app


# Sentinel distinguishing "body was not valid JSON" from a legitimately-parsed JSON null.
_INVALID = object()

# Hard ceiling on the buffered /register request body (DoS bound, red-team M4). A DCR client_metadata
# doc is a small JSON object (a few KB); 64 KiB is generous. Enforced as bytes accumulate so an
# unauthenticated client can't stream unbounded memory at this pre-auth endpoint.
_MAX_REGISTER_BODY = 64 * 1024  # 64 KiB


def _replay(body: bytes, trailing: dict | None = None):
    """A one-shot ASGI `receive` that yields the (mutated) body once, then disconnects."""
    sent = False

    async def _receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return trailing or {"type": "http.disconnect"}

    return _receive


def authorization_server_routes(mcp: FastMCP) -> list:
    """The OAuth 2.1 AS endpoints this server serves, for hosting at the ORIGIN ROOT of the parent
    app (create_app), NOT under the /mcp mount.

    Mirrors protected_resource_routes: returns [] unless the auth-server path is active (the RS-only
    and none-mode paths carry no provider → nothing to serve). When active, it builds the SDK's AS
    routes (/.well-known/oauth-authorization-server, /authorize, /token, /register, /revoke) at the
    root — where the AS metadata's issuer (the public origin) actually points a client — and:
      • wraps /register with the PINNED public-only coercion (requirement D), and
      • REPLACES the AS-metadata route so it advertises token_endpoint_auth_methods_supported ==
        ["none"] (LIVE-BUG FIX, ChatGPT can't connect) — see _public_only_metadata_route."""
    provider = getattr(mcp, "_stoa_oauth_provider", None)
    if provider is None:
        return []
    from mcp.server.auth.routes import create_auth_routes
    routes = create_auth_routes(
        provider=provider,
        issuer_url=mcp.settings.auth.issuer_url,
        client_registration_options=mcp.settings.auth.client_registration_options,
        revocation_options=mcp.settings.auth.revocation_options,
    )
    out = []
    for route in routes:
        path = getattr(route, "path", None)
        if path == "/register":
            route.app = _coerce_register_public_only(route.app)
        elif path == "/.well-known/oauth-authorization-server":
            route = _public_only_metadata_route(mcp)  # advertise auth_method "none" (public-only AS)
        out.append(route)
    return out


def _strip_host_only_slash(url: str) -> str:
    """Strip a SOLE trailing '/' from a HOST-ONLY origin (RFC 8414 §3.1 / RFC 8707 issuer form).

    pydantic AnyHttpUrl normalizes a bare origin — AnyHttpUrl("https://host") — to str
    "https://host/" WITH a trailing slash, and you CANNOT hold a slashless host-only AnyHttpUrl (any
    slashless value re-normalizes). RFC 8414 §3.3 requires the served issuer be code-point identical
    to the origin the well-known doc was fetched from, which for a host-only issuer is "https://host"
    with NO trailing slash (§3.1: "any terminating '/' MUST be removed"). A strict client (ChatGPT)
    enforces this and discards the connection on a mismatch.

    Guard: strip the trailing slash ONLY when the URL path is "" or "/" (a host-only origin). If the
    URL ever carries a real path (e.g. https://host/tenant1), leave it exactly as-is — we must never
    strip a slash that is part of a genuine path. Applied to the served issuer AND the RS
    authorization_servers entries (both derived from the same slashed AnyHttpUrl)."""
    if urlsplit(url).path in ("", "/"):
        return url.rstrip("/")
    return url


def _public_only_metadata_route(mcp: FastMCP):
    """A drop-in replacement for the SDK's AS-metadata route that advertises
    token_endpoint_auth_methods_supported == ["none"] (LIVE-BUG FIX — ChatGPT can't connect) AND
    serves a host-only `issuer` with NO trailing slash (LIVE-BUG FIX — RFC 8414 §3.3; ChatGPT
    completes OAuth then SILENTLY DISCONNECTS on the slash mismatch).

    Why replace, not mutate in place: the SDK's build_metadata HARDCODES
    token_endpoint_auth_methods_supported=["client_secret_post"] (the deployed build also shows
    client_secret_basic) with no hook to change it, and the metadata object is reachable from
    create_auth_routes' Route only via fragile closure archaeology through the CORSMiddleware wrapper
    (route.app is CORSMiddleware, whose .app is a request_response closure over the bound
    MetadataHandler.handle). So instead we rebuild the route from the SDK's OWN primitives
    (build_metadata + cors_middleware) — staying in lockstep with the SDK's shape — mutate the
    freshly-built OAuthMetadata's auth methods, then serve a HAND-PATCHED JSON dict so we can drop the
    issuer's trailing slash (pydantic re-normalizes any slashless AnyHttpUrl, so the strip MUST happen
    in the served bytes, not on the model).

    stoa's DCR issues PUBLIC clients ONLY (token_endpoint_auth_method="none" + PKCE); a strict public
    client (ChatGPT) reads this metadata to confirm it can authenticate at /token WITHOUT a secret, so
    RFC 8414 requires we advertise "none" (S256 PKCE — the actual protection — is already advertised
    via code_challenge_methods_supported). Our /revoke is public too, so we set the revocation
    endpoint's methods to ["none"] as well for internal consistency. Everything else in the doc
    (endpoints, scopes, S256) is byte-identical to what the SDK builds from the same options — we ONLY
    remove the issuer's host-only trailing slash. The served bytes match PydanticJSONResponse
    (model_dump_json(exclude_none=True)) except that one code point."""
    from mcp.server.auth.routes import build_metadata, cors_middleware
    from starlette.responses import Response
    from starlette.routing import Route
    metadata = build_metadata(
        issuer_url=mcp.settings.auth.issuer_url,
        service_documentation_url=None,
        client_registration_options=mcp.settings.auth.client_registration_options,
        revocation_options=mcp.settings.auth.revocation_options,
    )
    # Public-only AS: the token endpoint authenticates clients with no secret ("none" + PKCE).
    metadata.token_endpoint_auth_methods_supported = ["none"]
    # /revoke is public too — advertise "none" only when a revocation endpoint is actually exposed
    # (build_metadata sets revocation_endpoint iff revocation is enabled; keep the two in lockstep).
    if metadata.revocation_endpoint is not None:
        metadata.revocation_endpoint_auth_methods_supported = ["none"]
    # Serialize EXACTLY as PydanticJSONResponse does (model_dump_json(exclude_none=True)) so the doc
    # stays byte-identical to the SDK's — then hand-patch ONLY the issuer's host-only trailing slash.
    payload = json.loads(metadata.model_dump_json(exclude_none=True))
    payload["issuer"] = _strip_host_only_slash(payload["issuer"])
    body = json.dumps(payload).encode("utf-8")

    async def _handle(_request) -> Response:
        # Mirror MetadataHandler's PydanticJSONResponse: same media type + Cache-Control header.
        return Response(content=body, media_type="application/json",
                        headers={"Cache-Control": "public, max-age=3600"})

    return Route(
        "/.well-known/oauth-authorization-server",
        endpoint=cors_middleware(_handle, ["GET", "OPTIONS"]),
        methods=["GET", "OPTIONS"],
    )


def strip_baked_as_routes(sub_app) -> None:
    """Remove the AS endpoints FastMCP bakes into its streamable sub-app when auth_server_provider is
    set (SECURITY, PINNED). Mounted at /mcp, those baked routes would (a) resolve at /mcp/authorize,
    /mcp/register, … — locations no client's discovery points at — and (b) expose an UN-coerced
    /mcp/register (a confidential-client registration path that would bypass secret verification at
    /token). We serve the AS ONLY via the coerced, root-lifted copies from authorization_server_routes.
    The transport `/` route and the RFC 9728 /.well-known/oauth-protected-resource/* stay untouched.

    No-op when the sub-app carries no baked AS routes (RS-only / none-mode)."""
    sub_app.router.routes = [
        r for r in sub_app.router.routes if getattr(r, "path", None) not in _AS_ROUTE_PATHS]


class _BareMcpAlias:
    """ASGI endpoint that serves the streamable-HTTP transport at the BARE `/mcp` (no trailing slash)
    by replaying the request into the mounted sub-app with the scope Starlette's Mount would build
    for `/mcp/`.

    Why this exists (LIVE-BUG FIX — real clients couldn't connect): the RS discovery advertises
    `resource = <base>/mcp` (no slash), but `app.mount("/mcp", sub_app)` compiles to the regex
    `^/mcp/(?P<path>.*)$`, which matches `/mcp/` and `/mcp/…` but NOT the bare `/mcp`. Starlette's
    Router would normally 307-redirect `/mcp` → `/mcp/`, but on a built-SPA deploy the GET-only SPA
    catch-all (`@app.get("/{full_path:path}")`, registered after the mount) matches the bare `/mcp`
    FIRST and shadows that redirect: a client's POST /mcp → 405 (allow: GET), a GET /mcp → 404. So a
    real client (ChatGPT connected to the advertised no-slash `/mcp`) can't connect even though OAuth
    works. A redirect-based fix is fragile — clients renormalize slashes unpredictably and a 307
    across CloudFront can drop the body/method — so we serve the bare path DIRECTLY instead.

    Registered as a parent-app `Route("/mcp")` BEFORE the SPA catch-all (which is added last), so the
    bare path resolves to the transport, never the catch-all. `methods=None` (the Route default) means
    it matches EVERY method (POST/GET/DELETE/…), exactly like the mounted transport route — the
    transport itself owns method handling, so we don't 405 anything the mount wouldn't.

    Scope rewrite: on entry `scope["path"]` is `<outer_root_path>/mcp` (the exact-matched path). We
    hand the sub-app precisely what the Mount produces for `/mcp/` — `root_path = <that path>` and
    `path = <that path> + "/"` — so `get_route_path` inside the sub-app yields "/" and its transport
    route (at streamable_http_path="/") matches. Because we dispatch into the SAME sub-app instance,
    its full stack runs unchanged: the auth middleware (RequireAuthMiddleware/AuthenticationMiddleware)
    AND the SDK's transport Host/DNS-rebinding check both apply — the bare path is neither less
    authenticated nor less Host-guarded than `/mcp/`. The RFC 8707 audience binding is untouched:
    tokens are still minted/verified for `<base>/mcp`, and this route changes only where the SAME
    transport answers, not what's advertised."""

    def __init__(self, sub_app):
        self._sub_app = sub_app

    async def __call__(self, scope, receive, send):
        matched_path = scope["path"]  # == <outer_root_path>/mcp (this Route matched it exactly)
        scope = dict(scope)
        scope["root_path"] = matched_path
        scope["path"] = matched_path + "/"
        raw_path = scope.get("raw_path")
        if raw_path is not None:
            scope["raw_path"] = raw_path + b"/"
        await self._sub_app(scope, receive, send)


def bare_mcp_route(sub_app):
    """A Starlette Route serving the streamable-HTTP transport at the bare `/mcp` (no slash) via the
    given mounted sub-app. See _BareMcpAlias for the full rationale. Register it on the parent app
    BEFORE the SPA catch-all so the bare path reaches the transport instead of the GET-only shell."""
    from starlette.routing import Route
    return Route("/mcp", endpoint=_BareMcpAlias(sub_app))
