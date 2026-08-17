"""RP-initiated logout URL resolution (OIDC RP-Initiated Logout).

stoa's logout must end the IdP session too, not just the local stoa session — else the IdP silently
re-authenticates the user (they never see a login screen). This resolver picks where to send the
browser, provider-agnostically:
  1. the standard OIDC `end_session_endpoint` from discovery metadata (all major IdPs publish it,
     INCLUDING Cognito — its endpoint is the managed-login /logout);
  2. else a configured logout URL (`cognito_logout_url`) as an explicit override / for an IdP that
     omits the endpoint;
  3. else None → the caller keeps a safe local-only logout.

The RETURN-PARAM NAME depends on the endpoint FLAVOR, not on which branch found it (the live 2026-07-10
bug): a spec-compliant IdP (Keycloak/Okta/Auth0/Google/Azure) takes the RFC `post_logout_redirect_uri`,
but **Cognito's /logout requires `logout_uri`** (+ `client_id`) and REJECTS `post_logout_redirect_uri`
with "Required parameters missing" — even though Cognito advertises that /logout via the standard
`end_session_endpoint`. So we detect a Cognito endpoint by host (`*.amazoncognito.com`) and use its
param name regardless of how we found the URL.

The post-logout return target is ALWAYS the server-supplied `public_origin` (never a request/`next`
value), urlencoded — the open-redirect defense (the IdP also enforces its own registered-logout-URL
allowlist as defense in depth)."""
from __future__ import annotations

from urllib.parse import urlencode, urlsplit


def _is_cognito(url: str) -> bool:
    """True if `url`'s host is an Amazon Cognito hosted-UI domain (`*.amazoncognito.com`). Cognito's
    /logout takes `logout_uri`, not the RFC `post_logout_redirect_uri` — matched on the HOST (never a
    substring of the whole URL, which an attacker-influenced path/query could otherwise spoof)."""
    host = (urlsplit(url).hostname or "").lower()
    return host == "amazoncognito.com" or host.endswith(".amazoncognito.com")


def _with_return_param(base: str, *, client_id: str, return_to: str) -> str | None:
    """Append `client_id` + the correct return-URI param to `base`, or None if `base` isn't https://.

    Param name is chosen by endpoint flavor: Cognito → `logout_uri`; everything else → the RFC
    `post_logout_redirect_uri`. `base` is navigated to via window.location.assign on the client, so
    require https:// — a compromised/misconfigured trust root publishing a `javascript:`/`http:`/
    scheme-relative base must never be handed to the browser (hardening; triggering it requires owning
    the IdP metadata or operator config, so it's belt-and-suspenders, not an escalation). Uses `&`
    when the base already carries a query so an endpoint with an existing param (e.g. a tenant hint)
    can't produce a malformed double-`?`."""
    if not base.startswith("https://"):
        return None
    return_param = "logout_uri" if _is_cognito(base) else "post_logout_redirect_uri"
    q = urlencode({"client_id": client_id, return_param: return_to})
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}{q}"


def build_idp_logout_url(*, metadata: dict | None, client_id: str, public_origin: str,
                         cognito_logout_url: str) -> str | None:
    origin = (public_origin or "").rstrip("/")
    if not origin:
        return None                      # no known app origin → can't build a safe return; local logout
    return_to = origin + "/"
    # (1) the endpoint the IdP advertises via discovery (Cognito included — see module docstring), else
    # (2) an explicit configured override. The param name is flavor-detected inside _with_return_param,
    # so a Cognito endpoint works whether it arrived via metadata (1) or config (2).
    base = (metadata or {}).get("end_session_endpoint") or cognito_logout_url
    if not base:
        return None                      # (3) no logout endpoint → caller falls back to local '/' logout
    return _with_return_param(base, client_id=client_id, return_to=return_to)
