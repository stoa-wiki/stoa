"""Boot-time guard for the __Host- session cookie / http trap (red-team MEDIUM).

COOKIE_NAME = "__Host-stoa_session" requires Secure, so over plain http:// the browser SILENTLY drops
it → an infinite login loop with no diagnostic. validate_auth_config now fails closed at boot when
auth_mode=oidc and the redirect URL is http:// on a NON-localhost host, with an actionable message.
localhost http stays allowed (dev needs it, and Secure cookies ARE permitted on http://localhost per
the spec's localhost exception).
"""

import pytest

from stoa.auth.config import AuthMisconfigured, validate_auth_config
from stoa.config import Settings


def _oidc_settings(redirect_url: str) -> Settings:
    """A minimally-valid oidc config (secret + issuer + client id set so we test the http/__Host-
    guard in isolation, not the pre-existing secret/issuer guards or boot guard B — which now builds
    the provider registry at boot and needs a client id on the legacy path)."""
    return Settings(
        auth_mode="oidc",
        auth_session_secret="x" * 32,
        auth_oidc_issuer="https://idp.example.com",
        auth_oidc_client_id="testclient",
        auth_oidc_redirect_url=redirect_url,
    )


def test_oidc_http_non_localhost_redirect_refuses_boot():
    """oidc + http:// on a real host → AuthMisconfigured (the __Host- cookie would be dropped, an
    un-loginnable instance). The message must be actionable (mentions https)."""
    with pytest.raises(AuthMisconfigured) as exc:
        validate_auth_config(_oidc_settings("http://example.com/api/auth/callback"))
    assert "https" in str(exc.value).lower()


def test_oidc_https_redirect_boots():
    """oidc + https:// → fine (the normal deployed shape)."""
    validate_auth_config(_oidc_settings("https://example.com/api/auth/callback"))


@pytest.mark.parametrize("host", [
    "http://localhost:8000/api/auth/callback",
    "http://127.0.0.1:8000/api/auth/callback",
])
def test_oidc_http_localhost_redirect_boots(host):
    """localhost/127.0.0.1 over http is the dev path — must NOT be blocked (Secure cookies are
    allowed on http://localhost by the localhost exception)."""
    validate_auth_config(_oidc_settings(host))


def test_none_mode_http_redirect_is_ignored():
    """none-mode ignores the oidc redirect entirely — the guard must not fire when auth is off."""
    validate_auth_config(Settings(auth_mode="none", auth_oidc_redirect_url="http://example.com"))
