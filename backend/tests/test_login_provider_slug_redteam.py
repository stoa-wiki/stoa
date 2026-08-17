"""Red-team the two-provider login delta against the REAL backend (no engine change).

A signed-out sign-in card now sends `GET /api/auth/login?provider=<slug>&next=<return-to>`. These
tests assert the backend invariants that delta leans on hold — codified so a future edit can't quietly
reopen them:

  1. An UNKNOWN / hostile provider slug is a CLEAN 404 (never a 500, never a silent fallback into the
     default IdP — a fallback would log the user into the WRONG identity provider).
  2. The open-redirect fence (`safe_next`) still rejects absolute / cross-origin / protocol-relative /
     backslash / control-char `next` targets and only passes a same-origin root-relative path — both as
     a unit AND end-to-end through the real login+callback with the new `&provider=` param attached.
  3. The passwordless `email` login connection cannot AUTO-TRUST an email domain: trust-email is
     default-OFF and its coercion is domain-scoped, and `email_verified` is structurally fail-closed —
     so the `email` slug can never coerce a foreign-domain address to "verified" and link into it.

Most cases are pure config / route / pure-logic checks that need NO live IdP and NO database (the 404
fires at auth.py:110-111, before build_oauth / any session). The one end-to-end open-redirect case is
DB-backed (the callback persists an identity) and auto-skips when no Postgres is reachable.
"""
from __future__ import annotations

import pytest

from stoa.auth.redirect import safe_next


# ---------------------------------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------------------------------
@pytest.fixture()
def oidc_login_client(monkeypatch):
    """A TestClient on a REAL oidc-mode app (SessionMiddleware installed) with NO database.

    The login route's provider-slug validation (and thus the unknown-slug 404) fires BEFORE any
    session/DB use, and `rate_limit("login")` is an in-process token bucket — so the whole
    `GET /api/auth/login` surface these tests attack needs no Postgres. Legacy single-provider
    (`stoa_idp`) config by default; a test may set `auth_oidc_providers` + the per-slug env at request
    time (provider_names/build_oauth read live)."""
    from fastapi.testclient import TestClient

    from stoa.api import deps
    from stoa.api.app import create_app

    # oidc settings BEFORE create_app so SessionMiddleware is installed and boot validation passes.
    for _k, _v in dict(
        auth_mode="oidc",
        auth_session_secret="x" * 40,
        auth_oidc_issuer="https://issuer.example.com",
        auth_oidc_client_id="testclient",
        auth_oidc_client_secret="secret",
        auth_oidc_redirect_url="https://demo.example.com/api/auth/callback",
    ).items():
        monkeypatch.setattr(deps._settings, _k, _v, raising=False)

    app = create_app()
    client = TestClient(app, base_url="https://testserver")
    client.follow_redirects = False
    yield client, monkeypatch
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


# ---------------------------------------------------------------------------------------------------
# Invariant 1 — unknown / hostile provider slug is a clean 404, never a silent fallback
# ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("bad", [
    "definitely-not-configured",
    "../../etc/passwd",
    "google evil",                 # space-injected
    "stoa_idp\x00",                # NUL-suffixed reserved slug
    "GOOGLE",                      # case-mismatch (slugs are exact)
    "'; DROP TABLE identities;--",  # SQLi-shaped (must not reach any query — pure 404)
    "<script>alert(1)</script>",   # HTML-shaped (never reflected)
])
def test_unknown_provider_slug_is_clean_404(oidc_login_client, bad):
    # Legacy default => the only configured slug is `stoa_idp`; anything else is a login path that
    # does not exist. It must 404 (auth.py:110-111), NOT 500 and NOT bounce to the default provider.
    client, _ = oidc_login_client
    r = client.get("/api/auth/login", params={"provider": bad, "next": "/portal/"})
    assert r.status_code == 404
    # No stack-trace / detail leakage — a plain FastAPI 404 body only.
    body = r.text.lower()
    assert "traceback" not in body and "stoa.auth" not in body and "sqlalchemy" not in body
    # And the reflected slug is never echoed into an HTML/JS sink (defense against a reflected-XSS 404).
    assert bad not in r.text


def test_unknown_slug_does_not_fall_back_to_the_default_provider(oidc_login_client, monkeypatch):
    """TEETH for 'no silent fallback': with two real providers configured, a BLANK provider uses the
    default (302 to the IdP), but a GARBAGE slug 404s — it is NOT silently coerced to the default. A
    fallback here would log a user into the WRONG IdP than the button they clicked."""
    from authlib.integrations.starlette_client import StarletteOAuth2App

    client, mp = oidc_login_client
    # Two configured connections (read live by provider_names / build_oauth at request time).
    mp.setattr("stoa.api.deps._settings.auth_oidc_providers", "google,okta", raising=False)
    for env, val in {
        "STOA_AUTH_OIDC_GOOGLE_ISSUER": "https://accounts.google.com",
        "STOA_AUTH_OIDC_GOOGLE_CLIENT_ID": "gid",
        "STOA_AUTH_OIDC_GOOGLE_CLIENT_SECRET": "gsecret",
        "STOA_AUTH_OIDC_OKTA_ISSUER": "https://acme.okta.com",
        "STOA_AUTH_OIDC_OKTA_CLIENT_ID": "oid",
        "STOA_AUTH_OIDC_OKTA_CLIENT_SECRET": "osecret",
    }.items():
        mp.setenv(env, val)

    # Stub the IdP hand-off so a VALID provider redirects without a network fetch.
    async def _fake_redirect(self, request, redirect_uri, **kw):
        from starlette.responses import RedirectResponse
        return RedirectResponse(url="https://idp.example/authorize")

    monkeypatch.setattr(StarletteOAuth2App, "authorize_redirect", _fake_redirect, raising=True)

    # Blank provider → default (first configured = google) → a real hand-off (302/307).
    r_default = client.get("/api/auth/login", params={"next": "/portal/"})
    assert r_default.status_code in (302, 307)
    # Garbage provider → 404, NOT a 302 fallback into google.
    r_bad = client.get("/api/auth/login", params={"provider": "not-a-real-slug", "next": "/portal/"})
    assert r_bad.status_code == 404


def test_login_route_404s_when_auth_disabled(api_client):
    # none-mode: the login route 404s regardless of provider (auth.py:103-104) — the auth surface
    # never leaks into a deployment that has auth turned off.
    for provider in ("", "google", "email", "anything"):
        r = api_client.get("/auth/login", params={"provider": provider}, follow_redirects=False)
        assert r.status_code == 404


# ---------------------------------------------------------------------------------------------------
# Invariant 2 — open-redirect fence (unit + end-to-end through the new provider-carrying surface)
# ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("evil", [
    "https://evil.com",
    "//evil.com",
    "//user@evil.com",
    "/\\evil.com",
    "/\\/evil.com",
    "\\\\evil.com",
    "javascript:alert(1)",
    "data:text/html,x",
    "evil.com",
    " //evil.com",                       # leading-space evasion
    "/x\r\nLocation: http://evil.com",    # CRLF header injection
    "/x\t/evil.com",                      # TAB — browser-stripped to //evil
    "/ /evil.com",                   # unicode line separator
])
def test_safe_next_fences_external_redirects_the_portal_might_pass(evil):
    # The portal builds `next` from encodeURIComponent(location.pathname+search) → always same-origin;
    # this is defense-in-depth. A crafted external `next` is always fenced to "/".
    assert safe_next(evil) == "/"


def test_safe_next_passes_only_same_origin_paths():
    assert safe_next("/portal/account?x=1") == "/portal/account?x=1"
    assert safe_next("/") == "/"
    assert safe_next("") == "/"


@pytest.fixture()
def oidc_db_client(pg_url, monkeypatch):
    """oidc-mode app wired to a REAL test DB (the callback persists an identity), with the OIDC
    round-trip stubbed. Mirrors test_auth_login_return_to's fixture; auto-skips with no Postgres."""
    from authlib.integrations.starlette_client import StarletteOAuth2App
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session, sessionmaker

    from stoa.api import deps
    from stoa.api.app import create_app
    from stoa.models import Base

    for _k, _v in dict(
        auth_mode="oidc",
        auth_session_secret="x" * 40,
        auth_oidc_issuer="https://issuer.example.com",
        auth_oidc_client_id="testclient",
        auth_oidc_client_secret="secret",
        auth_oidc_redirect_url="https://demo.example.com/api/auth/callback",
    ).items():
        monkeypatch.setattr(deps._settings, _k, _v, raising=False)

    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)

    def _session_override():
        s = factory()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    app = create_app()
    app.dependency_overrides[deps.get_session] = _session_override

    async def _fake_metadata(self):
        return {"issuer": "https://issuer.example.com",
                "id_token_signing_alg_values_supported": ["RS256"]}

    async def _fake_redirect(self, request, redirect_uri, **kw):
        from starlette.responses import RedirectResponse
        return RedirectResponse(url="https://idp.example/authorize")

    async def _fake_token(self, request, **kwargs):
        return {"userinfo": {"sub": "user-1", "email": "u@example.com", "name": "U"}}

    monkeypatch.setattr(StarletteOAuth2App, "load_server_metadata", _fake_metadata, raising=True)
    monkeypatch.setattr(StarletteOAuth2App, "authorize_redirect", _fake_redirect, raising=True)
    monkeypatch.setattr(StarletteOAuth2App, "authorize_access_token", _fake_token, raising=True)

    client = TestClient(app, base_url="https://testserver")
    client.follow_redirects = False
    yield client
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    engine.dispose()


@pytest.mark.parametrize("evil", ["//evil.com", "https://evil.com", "/\\evil.com"])
def test_evil_next_with_provider_never_survives_to_the_redirect(oidc_db_client, evil):
    # END-TO-END through the NEW provider-carrying surface: even login?next=<evil>&provider=<slug>
    # followed by a successful callback lands on "/", never the attacker's origin.
    client = oidc_db_client
    r_login = client.get("/api/auth/login", params={"next": evil, "provider": "stoa_idp"})
    assert r_login.status_code in (302, 307)
    r_cb = client.get("/api/auth/callback", params={"state": "x", "code": "y"})
    assert r_cb.status_code in (302, 303, 307)
    assert r_cb.headers["location"] == "/"


def test_login_failure_ignores_next_even_with_provider(oidc_db_client, monkeypatch):
    # A forced login FAILURE must land on the fixed /?auth_error=login_failed — never the stashed
    # `next` — so an attacker can't chain a forced-failure + evil `next` (with a provider attached)
    # into an open redirect. Locks the untouched error branch on the new surface.
    from authlib.integrations.starlette_client import OAuthError, StarletteOAuth2App

    async def _fail_token(self, request, **kwargs):
        raise OAuthError(error="access_denied", description="nope")

    monkeypatch.setattr(StarletteOAuth2App, "authorize_access_token", _fail_token, raising=True)
    client = oidc_db_client
    client.get("/api/auth/login", params={"next": "//evil.com", "provider": "stoa_idp"})
    r = client.get("/api/auth/callback", params={"state": "x", "code": "y"})
    assert r.headers["location"] == "/?auth_error=login_failed"


# ---------------------------------------------------------------------------------------------------
# Invariant 3 — the `email` (passwordless) connection cannot auto-trust an email domain
# ---------------------------------------------------------------------------------------------------
def test_email_provider_defaults_trust_email_off_no_domain_coercion():
    # The two portal buttons are the `google` + `email` slugs. With NO per-slug env set, the `email`
    # connection's policy MUST be the safe default: trust-email OFF and an EMPTY owned-domain list, so
    # it can never coerce an unverified address to "verified" (the cross-provider takeover vector).
    from stoa.auth.provider_policy import build_policies

    pol = build_policies(["email"])["email"]
    assert pol.trust_email is False
    assert pol.email_domains == ()


def test_email_verified_is_structurally_fail_closed():
    # `email_verified` is fail-closed: absent / non-bool / the string "false" all resolve to unverified,
    # so a passwordless login can't slip an unverified email into the account-linking key.
    from stoa.auth.oidc import identity_from_userinfo

    _, _, _, verified_absent = identity_from_userinfo({"sub": "s1"})
    assert verified_absent is False
    _, _, _, verified_false_str = identity_from_userinfo(
        {"sub": "s2", "email": "a@b.com", "email_verified": "false"})
    assert verified_false_str is False
    _, _, _, verified_true = identity_from_userinfo(
        {"sub": "s3", "email": "a@b.com", "email_verified": True})
    assert verified_true is True


def test_default_email_policy_never_coerces_a_foreign_domain_to_verified():
    # Even if a hostile userinfo asserts nothing, the DEFAULT `email` policy leaves an unverified email
    # unverified — trust-email would only ADD verification for an IN-DOMAIN address, and it is OFF here.
    from stoa.auth.provider_policy import build_policies

    pol = build_policies(["email"])["email"]
    nc = pol.apply({"sub": "attacker", "email": "victim@corp.example", "email_verified": False})
    assert nc.email == "victim@corp.example"
    assert nc.email_verified is False
