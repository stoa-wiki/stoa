from stoa.config import Settings
from stoa.oauth.config import oauth_as_active, as_issuer_base


def test_oauth_as_off_by_default():
    assert Settings().oauth_as_enabled is False


def test_as_inactive_when_flag_off_even_with_auth():
    s = Settings(auth_mode="oidc", oauth_as_enabled=False)
    assert oauth_as_active(s) is False


def test_as_inactive_in_none_mode_even_if_flag_on():
    # none-mode has no identities/login → an AS makes no sense; must stay inactive.
    s = Settings(auth_mode="none", oauth_as_enabled=True)
    assert oauth_as_active(s) is False


def test_as_active_requires_flag_and_nonnone_auth():
    s = Settings(auth_mode="oidc", oauth_as_enabled=True,
                 auth_public_origin="https://demo.example.com")
    assert oauth_as_active(s) is True


def test_issuer_base_prefers_public_origin():
    s = Settings(auth_public_origin="https://demo.example.com",
                 auth_oidc_redirect_url="https://demo.example.com/api/auth/callback")
    assert as_issuer_base(s) == "https://demo.example.com"


def test_issuer_base_falls_back_to_redirect_origin():
    s = Settings(auth_public_origin="",
                 auth_oidc_redirect_url="https://demo.example.com/api/auth/callback")
    assert as_issuer_base(s) == "https://demo.example.com"


def test_issuer_base_defaults_to_localhost_when_unset():
    s = Settings(auth_public_origin="", auth_oidc_redirect_url="")
    assert as_issuer_base(s) == "http://localhost:8000"
