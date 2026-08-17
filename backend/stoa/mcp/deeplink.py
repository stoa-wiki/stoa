"""Server-side construction + boundary validation of stoa deep-link URLs.

**Why this exists (the real threat).** The ask response now carries a `stoa_url` per source — a
resolvable link that opens the exact source back in stoa. The genuine risk is NOT the link "leaking"
(it sits behind stoa auth and exposes only ids already shared via citations); it is a *malicious
document* injecting a crafted URL that an MCP client auto-renders — the markdown-image/link exfil
class, the exfiltration leg of the lethal trifecta. So the load-bearing invariant is:

    a stoa_url is BUILT by stoa from TRUSTED internal ids only, and NO byte of ingested/LLM content
    ever reaches ANY component of the URL (scheme / host / path / query / fragment).

`build_source_url` enforces that structurally: it accepts only a public origin (config, trusted) +
UUID-typed ids + an integer passage anchor. A title, claim text, or any string that isn't a real
UUID cannot be interpolated — it raises instead. `assert_internal_https_url` is the defense-in-depth
boundary that re-checks the *result*: https (http only for loopback dev), exact-match host, no
credentials/whitespace/control chars, no `javascript:`/`data:`/`file:`/`vbscript:` — and RAISES on
any violation. This URL is a distinct STRUCTURED field; it is never interpolated into the sanitized
`answer` prose and is NEVER passed through `sanitize_text` (which strips URLs and would mangle it).
"""
from __future__ import annotations

import logging
import re
import uuid
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

__all__ = ["UnsafeSourceUrl", "assert_internal_https_url", "build_source_url", "public_origin_for"]

# Hosts for which plain http is acceptable (local single-user / dev). Everything else MUST be https.
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
# Any C0/C1 control char or whitespace anywhere in a URL is illegitimate for our machine-built links
# (a smuggling/So-spoof vector); reject rather than try to clean.
_BAD_CHARS_RE = re.compile(r"[\x00-\x20\x7f-\x9f]")


class UnsafeSourceUrl(ValueError):
    """Raised when a would-be stoa_url violates the internal-https boundary. A subclass of
    ValueError so callers can catch either. The caller (the response boundary) treats this as
    'omit THIS one source's link, keep the citation, LOG it' — never a failed response."""


def _host_port(origin: str) -> tuple[str, str]:
    """(lowercased host, port-or-'') for an origin's netloc, stripping any userinfo. urlsplit already
    separates netloc; we lowercase the host for case-insensitive comparison (hosts are ASCII-CI)."""
    parts = urlsplit(origin)
    host = (parts.hostname or "").lower()
    port = "" if parts.port is None else str(parts.port)
    return host, port


def assert_internal_https_url(url: str, *, allowed_origin: str) -> str:
    """Boundary check: `url` MUST be an internal stoa https URL on the EXACT allowed host.

    Raises UnsafeSourceUrl on ANY violation:
      * scheme not https (http tolerated ONLY when the host is loopback — local dev),
      * host/port not an exact match for `allowed_origin` (no wildcards — EchoLeak's allowlist was
        too wide),
      * userinfo present (`user:pass@host` — a phishing/confusion vector),
      * any whitespace or control char anywhere in the string.
    Returns `url` unchanged on success. `allowed_origin` is the configured public origin
    (scheme://host[:port]); an empty/blank origin can never authorize a URL → always raises.
    """
    if not url or _BAD_CHARS_RE.search(url):
        raise UnsafeSourceUrl("url is empty or contains control/whitespace characters")
    if not allowed_origin:
        raise UnsafeSourceUrl("no allowed origin configured")
    parts = urlsplit(url)
    scheme = (parts.scheme or "").lower()
    host, port = _host_port(url)
    # No credentials in the authority (urlsplit exposes username/password if a `@` is present).
    if parts.username is not None or parts.password is not None:
        raise UnsafeSourceUrl("url must not contain userinfo/credentials")
    allow_host, allow_port = _host_port(allowed_origin)
    if not host or host != allow_host or port != allow_port:
        raise UnsafeSourceUrl(f"host {host!r}:{port!r} != allowed {allow_host!r}:{allow_port!r}")
    if scheme == "https":
        return url
    if scheme == "http" and host in _LOOPBACK_HOSTS:
        return url  # local single-user / dev over loopback only
    raise UnsafeSourceUrl(f"scheme {scheme!r} not allowed (https, or http on loopback only)")


def _coerce_uuid(value) -> uuid.UUID:
    """Accept a uuid.UUID or a canonical-UUID string ONLY. Any other string (a title, claim text,
    an injected path/scheme) fails — this is the structural guarantee that no ingested/LLM content
    can reach the URL path. Raises UnsafeSourceUrl (never a bare ValueError to the caller)."""
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        raise UnsafeSourceUrl(f"id {value!r} is not a UUID — refusing to build a URL from it")


def build_source_url(*, public_origin: str, brain_id, source_id, passage: int | None = None) -> str:
    """Construct a resolvable internal deep-link to a source from TRUSTED internal ids ONLY.

    Emits exactly `https://<origin>/brains/{uuid}/sources/{uuid}` with an optional
    `#passage-{int}` fragment — the single allowlisted template. `brain_id`/`source_id` MUST be
    UUIDs (or canonical-UUID strings); `passage` MUST be a non-negative int. Any other input raises
    UnsafeSourceUrl, so a document title / claim text / crafted scheme can never become the URL. The
    built URL is re-validated by `assert_internal_https_url` before return (defense-in-depth even
    though the inputs are trusted). `public_origin` is `settings.auth_public_origin` (or a derived
    request origin) — configuration, never ingested content.
    """
    origin = (public_origin or "").strip().rstrip("/")
    if not origin:
        raise UnsafeSourceUrl("no public origin configured — cannot build a deep-link")
    bid = _coerce_uuid(brain_id)
    sid = _coerce_uuid(source_id)
    path = f"/brains/{bid}/sources/{sid}"
    if passage is not None:
        if isinstance(passage, bool) or not isinstance(passage, int):
            raise UnsafeSourceUrl(f"passage {passage!r} is not an int")
        if passage < 0:
            raise UnsafeSourceUrl(f"passage {passage!r} must be non-negative")
        path += f"#passage-{passage}"
    return assert_internal_https_url(origin + path, allowed_origin=origin)


def public_origin_for(settings, request=None) -> str:
    """Resolve the browser-facing origin used to build deep-links. Prefer the explicitly configured
    public origin (set behind a proxy/CDN), else the OIDC redirect's origin (it encodes the public
    scheme://host), else — for a local/direct request — the request's own base origin. Returns ""
    when nothing resolves (then build_source_url omits the link honestly)."""
    from stoa.origins import origin_of
    origin = getattr(settings, "auth_public_origin", "") or origin_of(
        getattr(settings, "auth_oidc_redirect_url", "") or "")
    if origin:
        return origin.rstrip("/")
    if request is not None:
        try:
            return origin_of(str(request.base_url))
        except Exception:  # noqa: BLE001 — a base_url quirk must never break an answer
            return ""
    return ""
