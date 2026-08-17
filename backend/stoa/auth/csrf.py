"""CSRF protection for COOKIE-authenticated writes.

The session store MINTS a synchronizer token (`SessionStore._Entry.csrf`, `csrf_for()`), but until
this guard nothing ENFORCED it — only `SameSite=Lax` protected state-changing requests, which is a
partial mitigation (it doesn't cover top-level navigations/forms in every browser, and Lax is a
default-not-a-fence). This adds the two standard defenses: an Origin/Referer allowlist check
AND a synchronizer-token header, required together on every cookie-authed unsafe request.

The bearer/PAT path is EXEMPT by design: a cross-site attacker cannot set an `Authorization` header
on a forged request (it's not sent automatically like a cookie), so bearer requests are inherently
CSRF-safe. Requiring a token there would break the CLI/MCP (which authenticate with bearer). none-mode
is a complete no-op (no sessions exist). These early-returns are what keep the guard invisible to the
local single-user path and to the existing suite.
"""

from __future__ import annotations

import hmac
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request, status

from stoa.api.deps import get_settings_dep
from stoa.config import Settings


def _same_origin(a, b) -> bool:
    """True iff two urlsplit results share scheme + host + port EXACTLY. Strict by design: no suffix/
    substring matching (that's an open-redirect/CSRF footgun). Host compared case-insensitively.

    Defensive: `.port` on a urlsplit result raises ValueError for a malformed port (e.g. an incoming
    `Origin: https://h:notaport` — attacker/garbage input on a security path). Treat any such value as
    NOT a match (return False) so the caller raises the normal 403 'CSRF: bad origin' rather than
    letting a raw exception surface as a 500. This only ever makes the check STRICTER (a value we can't
    fully parse can't be proven same-origin), never looser."""
    try:
        return (a.scheme == b.scheme
                and (a.hostname or "").lower() == (b.hostname or "").lower()
                and a.port == b.port)
    except ValueError:
        return False


def _public_origin(settings: Settings) -> str:
    """The instance's browser-facing origin when it runs behind a reverse proxy / CDN that rewrites
    Host (e.g. CloudFront) — sourced ONLY from configuration, never from spoofable X-Forwarded-* /
    Forwarded headers (trusting those to decide the CSRF authority is a classic bypass). Prefer the
    explicit `auth_public_origin`; else DERIVE it from `auth_oidc_redirect_url` (which already encodes
    the public scheme://host[:port], e.g. https://cf.example.com/api/auth/callback) so the check can't
    silently drift from what the deploy already configured. Empty ⇒ no configured public origin (the
    request's own base_url stays the sole authority — direct/local serving)."""
    explicit = (settings.auth_public_origin or "").strip()
    if explicit:
        return explicit
    redirect = (settings.auth_oidc_redirect_url or "").strip()
    if redirect:
        parts = urlsplit(redirect)
        if parts.scheme and parts.netloc:
            # netloc carries host[:port] AND may include userinfo (urlsplit does NOT strip a
            # `user@` prefix) — but the actual origin match is on scheme + host + port via
            # _same_origin (which reads `.hostname`, ignoring any userinfo on both sides), so
            # userinfo here never affects the decision. Path/query/fragment are dropped by using
            # only scheme + netloc.
            return f"{parts.scheme}://{parts.netloc}"
    return ""


def _origin_allowed(origin: str, request: Request, settings: Settings) -> bool:
    """True iff the Origin/Referer's scheme+host+port matches an ALLOWED origin, where the allowed set
    is {the request's own base_url} ∪ {the configured public origin, if any}.

    An empty Origin AND empty Referer on a cookie-authed unsafe request is treated as NOT allowed by
    the caller (this helper is only reached with a non-empty value) — we never fail open.

    base_url reflects the request's scheme://host[:port]/ as the app sees it — correct for local/dev
    and direct-serve. Behind a TLS-terminating, Host-rewriting proxy/CDN (CloudFront) the app's
    base_url is the INTERNAL proxy->app origin (http://<alb-dns>/), not what the browser sent, so a
    legitimate same-site Origin would be rejected; the configured public origin (from config, never a
    request header) restores the match. Comparison stays a strict exact scheme+host+port match against
    each allowed origin — a genuinely cross-origin value (evil.com) matches neither and is rejected."""
    if not origin:
        return False
    got = urlsplit(origin)
    if not got.scheme or not got.hostname:
        return False  # a malformed / relative Referer can't be proven same-origin → reject.
    # (a) the app's own base_url (existing same-origin behavior — local/dev/direct-serve).
    if _same_origin(got, urlsplit(str(request.base_url))):
        return True
    # (b) the configured public origin (reverse-proxy / CDN case), if one is set.
    public = _public_origin(settings)
    if public and _same_origin(got, urlsplit(public)):
        return True
    return False


def csrf_protect(request: Request,
                 settings: Settings = Depends(get_settings_dep)) -> None:
    """CSRF guard for COOKIE-authenticated writes. No-op when auth is off, for safe methods,
    and for requests with NO session cookie (a bearer/PAT-only CLI/MCP call — not cookie-driven, so
    not CSRF-able). For a request that carries a session cookie on an unsafe method, require BOTH:
    (1) Origin (or Referer) matches the app's own origin, and (2) an X-CSRF-Token header equal to the
    session's synchronizer token — regardless of any Authorization header (see the cookie-present note
    below: a junk bearer must NOT disable CSRF for a cookie session)."""
    if settings.auth_mode == "none":
        return
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    # The decision is COOKIE-PRESENT → enforce; NO-COOKIE → exempt. We deliberately do NOT key the
    # bearer exemption off the Authorization header, because that was a live bypass (red-team HIGH):
    # the guard used to skip on any header merely starting with "bearer ", but current_identity treats
    # a bad bearer as None and FALLS THROUGH to authorize on the session cookie — so `Bearer garbage`
    # + the victim's cookie skipped CSRF yet still authorized. The cookie is what actually authenticates
    # a browser write, so its presence is the trigger. A genuine CLI/MCP call carries a valid bearer and
    # NO cookie → the no-cookie branch below exempts it (an attacker can't set Authorization cross-site,
    # so a bearer-only request is inherently CSRF-safe). A bearer alongside a cookie is still enforced
    # (defense in depth — an Authorization header never disables CSRF for a cookie session).
    from stoa.auth.session import COOKIE_NAME
    sid = request.cookies.get(COOKIE_NAME)
    if not sid:
        # No session cookie → the only way this authorizes is a valid bearer (CLI/MCP), which a
        # cross-site attacker cannot forge. Nothing to CSRF-protect; a bad bearer here 401s in
        # current_identity, not a CSRF 403.
        return
    # A session cookie IS present → this is a cookie-authenticable write. Enforce CSRF.
    # (1) Origin/Referer allowlist check. Empty Origin AND empty Referer → reject (don't fail open).
    # The allowed set is the app's own base_url PLUS the configured public origin (reverse-proxy/CDN
    # case) — see _origin_allowed / _public_origin. `settings` is already a Depends param here.
    origin = request.headers.get("origin") or request.headers.get("referer") or ""
    if not _origin_allowed(origin, request, settings):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF: bad origin")
    # (2) Synchronizer token: the X-CSRF-Token header must equal this session's server-side token.
    token = request.headers.get("x-csrf-token", "")
    expected = request.app.state.session_store.csrf_for(sid)
    if not expected or not token or not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="CSRF: missing/invalid token")
