"""Boot-guard tests.

Two fail-closed startup guards in validate_auth_config:
  A) the OAuth AS requires an https public origin (localhost http exempt for dev);
  B) a bad/unbuildable OIDC provider slug fails at BOOT (AuthMisconfigured), not on the first /login
     500 — while the empty-providers legacy path still boots and boot validation stays fully offline.
"""
import pytest


def test_as_requires_https_issuer():
    # Isolate Guard A: the REDIRECT url is https (so the pre-existing __Host- cookie guard can't
    # fire), only the PUBLIC ORIGIN is http → the sole thing that can raise here is Guard A. Assert
    # the message is Guard A's (mentions the authorization server + https), not the __Host- one, so
    # this test goes red if Guard A were deleted rather than being masked by the cookie guard.
    from stoa.auth.config import validate_auth_config, AuthMisconfigured
    from stoa.config import Settings
    s = Settings(auth_mode="oidc", oauth_as_enabled=True, auth_session_secret="x"*32,
                 auth_oidc_issuer="https://idp", auth_oidc_client_id="c",
                 auth_oidc_redirect_url="https://demo.example.com/api/auth/callback",  # https → __Host- guard inert
                 auth_public_origin="http://demo.example.com")  # http origin → only Guard A can raise
    with pytest.raises(AuthMisconfigured) as exc:
        validate_auth_config(s)
    msg = str(exc.value).lower()
    assert "authorization server" in msg and "https" in msg


def test_as_ok_with_https():
    from stoa.auth.config import validate_auth_config
    from stoa.config import Settings
    s = Settings(auth_mode="oidc", oauth_as_enabled=True, auth_session_secret="x"*32,
                 auth_oidc_issuer="https://idp", auth_oidc_client_id="c",
                 auth_oidc_redirect_url="https://demo.example.com/api/auth/callback",
                 auth_public_origin="https://demo.example.com")
    validate_auth_config(s)  # no raise


def test_as_localhost_http_ok_for_dev():
    from stoa.auth.config import validate_auth_config
    from stoa.config import Settings
    s = Settings(auth_mode="oidc", oauth_as_enabled=True, auth_session_secret="x"*32,
                 auth_oidc_issuer="https://idp", auth_oidc_client_id="c",
                 auth_oidc_redirect_url="http://localhost:8000/api/auth/callback",
                 auth_public_origin="http://localhost:8000")
    validate_auth_config(s)  # localhost http is exempt


def test_as_off_does_not_require_https():
    # Off-switch isolation: AS OFF + an HTTP public origin (which WOULD trip Guard A if the flag were
    # mis-evaluated) + an https redirect (so the __Host- guard stays inert). It boots ONLY because the
    # AS is off — this would go red if the off-switch broke, unlike an all-https config that passes
    # regardless.
    from stoa.auth.config import validate_auth_config
    from stoa.config import Settings
    s = Settings(auth_mode="oidc", oauth_as_enabled=False, auth_session_secret="x"*32,
                 auth_oidc_issuer="https://idp", auth_oidc_client_id="c",
                 auth_oidc_redirect_url="https://demo.example.com/api/auth/callback",
                 auth_public_origin="http://demo.example.com")  # http origin — Guard A would trip if flag mis-read
    validate_auth_config(s)  # no raise (AS off)


def test_bad_provider_slug_fails_at_boot():
    from stoa.auth.config import validate_auth_config, AuthMisconfigured
    from stoa.config import Settings
    s = Settings(auth_mode="oidc", oauth_as_enabled=False, auth_session_secret="x"*32,
                 auth_oidc_issuer="https://idp", auth_oidc_client_id="c",
                 auth_oidc_redirect_url="https://demo.example.com/api/auth/callback",
                 auth_public_origin="https://demo.example.com",
                 auth_oidc_providers="github")  # github is rejected by the registry
    with pytest.raises(AuthMisconfigured):
        validate_auth_config(s)


def test_empty_providers_legacy_path_boots():
    from stoa.auth.config import validate_auth_config
    from stoa.config import Settings
    s = Settings(auth_mode="oidc", oauth_as_enabled=False, auth_session_secret="x"*32,
                 auth_oidc_issuer="https://idp", auth_oidc_client_id="c",
                 auth_oidc_redirect_url="https://demo.example.com/api/auth/callback",
                 auth_public_origin="https://demo.example.com",
                 auth_oidc_providers="")  # legacy single-provider path (issuer + client id set → boots)
    validate_auth_config(s)  # no raise


def test_legacy_missing_client_id_fails_at_boot():
    # The DEPLOYED legacy/Cognito path: issuer set but client id MISSING. Before the fix this booted
    # OK (the issuer check above doesn't cover client id) then 500'd on first login — exactly the
    # opaque failure Guard B exists to prevent. Now the empty-providers path routes through
    # build_registry at boot too, so it fails closed identically to the multi-provider path.
    from stoa.auth.config import validate_auth_config, AuthMisconfigured
    from stoa.config import Settings
    s = Settings(auth_mode="oidc", oauth_as_enabled=False, auth_session_secret="x"*32,
                 auth_oidc_issuer="https://idp", auth_oidc_client_id="",   # MISSING client id
                 auth_oidc_redirect_url="https://demo.example.com/api/auth/callback",
                 auth_public_origin="https://demo.example.com", auth_oidc_providers="")
    with pytest.raises(AuthMisconfigured):
        validate_auth_config(s)
