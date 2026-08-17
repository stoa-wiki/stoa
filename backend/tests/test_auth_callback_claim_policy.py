"""The per-connection claim-policy is WIRED into the OIDC login callback.

The callback builds the CHOSEN provider's ProviderPolicy and applies it to the id_token/userinfo
BEFORE resolve_or_link — so a connection's real claim NAMES are mapped onto stoa's four claims, the
email is canonicalized, and the (default-OFF, boot-gated) trust-email coercion takes effect at login.

These tests drive the REAL /api/auth/callback over the real app (SessionMiddleware + DB), stubbing
only authlib's token exchange (as test_auth_login_return_to.py does). They assert:
  (a) a CUSTOM-claims + trust-email-ON connection resolves the mapped subject/email/name and a
      coerced email_verified=True — proving the policy ran before resolve_or_link;
  (b) the DEFAULT/legacy provider path passes EXACTLY what identity_from_userinfo would have produced
      (byte-identical backward-compat) — including the fail-closed email_verified string coercion;
  (c) a userinfo missing the subject claim still lands as login_failed (a KeyError from policy.apply
      must be caught, never a 500).

The spy captures resolve_or_link's kwargs (the wiring contract) while DELEGATING to the real
resolve_or_link, so the DB stays consistent and the callback completes end-to-end.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from stoa.models import Base


def _build_client(pg_url, deps):
    """A TestClient on a REAL oidc-mode app (SessionMiddleware + request.session), DB-backed so the
    callback can persist an identity. Returns (client, factory, engine)."""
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

    from stoa.api.app import create_app
    app = create_app()
    app.dependency_overrides[deps.get_session] = _session_override
    # base_url=https so the Secure session cookie set on /login rides to /callback (mirrors the
    # HTTPS/CloudFront deployment). follow_redirects=False so we can read the callback's Location.
    client = TestClient(app, base_url="https://testserver")
    client.follow_redirects = False
    return client, factory, engine


def _spy_resolve_or_link(monkeypatch):
    """Patch the callback's resolve_or_link with a spy that records each call's kwargs and DELEGATES
    to the real implementation (keeps the DB consistent + lets the callback finish). Returns the list
    the kwargs are appended to."""
    import stoa.api.routes.auth as auth_route
    import stoa.auth.linking as linking

    calls: list[dict] = []
    real = linking.resolve_or_link

    def _spy(session, **kwargs):
        calls.append(dict(kwargs))
        return real(session, **kwargs)

    monkeypatch.setattr(auth_route, "resolve_or_link", _spy, raising=True)
    return calls


def _stub_token(monkeypatch, userinfo_box):
    """Stub authlib's token exchange to return {'userinfo': <current box value>} so the callback runs
    without a real IdP. `userinfo_box` is a dict holding the current userinfo under key 'ui', so a
    single stub can serve a loop of cases. Also stubs load_server_metadata — the callback's Task-8
    id_token hardening (secure_id_token_options) loads discovery metadata before the exchange, so a
    stubbed flow must supply it offline (content is inert here since authorize_access_token is stubbed
    and ignores the derived claims_options). `**kwargs` absorbs that claims_options kwarg."""
    from authlib.integrations.starlette_client import StarletteOAuth2App

    async def _fake_token(self, request, **kwargs):
        return {"userinfo": dict(userinfo_box["ui"])}

    async def _fake_metadata(self):
        return {"issuer": "https://idp.example",
                "id_token_signing_alg_values_supported": ["RS256"]}

    monkeypatch.setattr(StarletteOAuth2App, "authorize_access_token", _fake_token, raising=True)
    monkeypatch.setattr(StarletteOAuth2App, "load_server_metadata", _fake_metadata, raising=True)


# --- fixtures -------------------------------------------------------------------------------------

@pytest.fixture()
def federate_client(pg_url, monkeypatch):
    """A multi-provider `federate` connection with CUSTOM claim names (mail/guid/cn/roles) +
    trust-email ON. Trust-email is boot-gated, so the fixture also satisfies the guards (an owned-
    email-domain list + owner allowlist + non-managed) so create_app boots. The owned domain `corp.io`
    also SCOPES the coercion: the connection asserts mail=Alice@Corp.IO, whose domain is in the list,
    so email_verified is coerced True."""
    import stoa.auth.bootstrap as bootstrap
    from stoa.api import deps

    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    monkeypatch.setattr(deps._settings, "auth_session_secret", "x" * 40, raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_redirect_url",
                        "https://example.cloudfront.net/api/auth/callback", raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_providers", "federate", raising=False)
    monkeypatch.setattr(deps._settings, "auth_owner_emails", "alice@corp.io", raising=False)
    # non-managed engine → trust-email guard C (pooled refusal) is inert.
    monkeypatch.setattr(bootstrap, "_identity_provisioner", None, raising=False)
    # The connection's OIDC config + its CUSTOM claim-name mapping + trust-email capability.
    monkeypatch.setenv("STOA_AUTH_OIDC_FEDERATE_ISSUER", "https://federate.example.com")
    monkeypatch.setenv("STOA_AUTH_OIDC_FEDERATE_CLIENT_ID", "fedclient")
    monkeypatch.setenv("STOA_AUTH_OIDC_FEDERATE_EMAIL_CLAIM", "mail")
    monkeypatch.setenv("STOA_AUTH_OIDC_FEDERATE_SUBJECT_CLAIM", "guid")
    monkeypatch.setenv("STOA_AUTH_OIDC_FEDERATE_NAME_CLAIM", "cn")
    monkeypatch.setenv("STOA_AUTH_OIDC_FEDERATE_GROUPS_CLAIM", "roles")
    monkeypatch.setenv("STOA_AUTH_OIDC_FEDERATE_TRUST_EMAIL", "true")
    monkeypatch.setenv("STOA_AUTH_OIDC_FEDERATE_EMAIL_DOMAINS", "corp.io")

    client, factory, engine = _build_client(pg_url, deps)
    yield client, monkeypatch, factory
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    engine.dispose()


@pytest.fixture()
def legacy_client(pg_url, monkeypatch):
    """The LEGACY single-provider path (empty auth_oidc_providers → `stoa_idp`): standard claim names,
    trust-email off — i.e. the pre-existing default login path (the deployed Cognito shape)."""
    from stoa.api import deps

    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_issuer",
                        "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_test", raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_client_id", "testclient", raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_client_secret", "secret", raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_providers", "", raising=False)
    monkeypatch.setattr(deps._settings, "auth_session_secret", "x" * 40, raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_redirect_url",
                        "https://example.cloudfront.net/api/auth/callback", raising=False)

    client, factory, engine = _build_client(pg_url, deps)
    yield client, monkeypatch, factory
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    engine.dispose()


# --- (a) custom claim mapping + trust-email at login ----------------------------------------------

def test_callback_maps_custom_claims_and_applies_trust_email(federate_client):
    client, monkeypatch, factory = federate_client
    calls = _spy_resolve_or_link(monkeypatch)
    # The IdP asserts its OWN claim names (guid/mail/cn/roles) and NO email_verified — trust-email
    # must coerce verification on the canonical email before resolve_or_link keys on it.
    box = {"ui": {"guid": "F-123", "mail": "Alice@Corp.IO", "cn": "Alice A",
                  "roles": ["eng", "admins"]}}
    _stub_token(monkeypatch, box)

    r = client.get("/api/auth/callback", params={"state": "x", "code": "y"})

    assert r.status_code in (302, 303, 307)
    assert "auth_error" not in r.headers["location"]   # success, not login_failed
    assert len(calls) == 1
    kw = calls[0]
    assert kw["provider"] == "federate"
    assert kw["subject"] == "F-123"                    # mapped from `guid`
    assert kw["email"] == "alice@corp.io"              # mapped from `mail`, canonicalized
    assert kw["display_name"] == "Alice A"             # mapped from `cn`
    assert kw["email_verified"] is True                # trust-email coercion (userinfo asserted none)
    # Security-critical wiring pin (Task-5 review): the callback MUST forward THIS connection's
    # trust_email flag into resolve_or_link so the fail-closed cross-provider link gate sees it. A
    # trust-email connection => True. A regression that drops the kwarg (or hardcodes it) fails here.
    assert kw["trust_email"] is True
    # Phase-3 seam: groups are COMPUTED in the callback but NOT consumed — resolve_or_link's
    # signature must stay unchanged (no `groups` kwarg) until groups→roles is built.
    assert "groups" not in kw

    # End-to-end: the coerced-verified email is persisted as the identity's linking key (Fix A stores
    # "" for an UNVERIFIED login), and owner-eligibility (allowlist + verification) crowns the owner.
    from stoa.models import Identity as IdentityRow, IdentityLogin
    with factory() as s:
        login = s.execute(select(IdentityLogin).where(
            IdentityLogin.provider == "federate", IdentityLogin.subject == "F-123")).scalars().one()
        row = s.get(IdentityRow, login.identity_id)
        assert row.email == "alice@corp.io"
        assert row.is_owner is True
        # This connection CONFIGURES a groups claim (roles), so the login snapshots the
        # mapped group membership onto the identity row + stamps it — group sharing is live here.
        assert row.groups == ["eng", "admins"]
        assert row.groups_stamped_at is not None


def test_callback_no_groups_claim_configured_does_not_snapshot(legacy_client, monkeypatch):
    """A connection with NO groups claim configured (the legacy/default path) captures NO
    group data — set_identity_groups is NEVER called, and the identity row's groups stay empty + the
    stamp NULL. Strictly byte-identical to the pre-group-sharing behavior (no write, no stamp, no group query)."""
    client, mp, factory = legacy_client
    import stoa.api.routes.auth as auth_route
    calls: list = []
    real = auth_route.set_identity_groups
    monkeypatch.setattr(auth_route, "set_identity_groups",
                        lambda *a, **k: (calls.append((a, k)), real(*a, **k))[1], raising=True)

    box = {"ui": {"sub": "no-groups", "email": "ng@x.io", "name": "No Groups",
                  "groups": ["should-be-ignored"]}}  # IdP DOES emit `groups`, but it's not configured
    _stub_token(mp, box)
    r = client.get("/api/auth/callback", params={"state": "x", "code": "y"})
    assert "auth_error" not in r.headers["location"]
    assert calls == []  # set_identity_groups NOT called (no groups claim configured)

    from stoa.models import Identity as IdentityRow, IdentityLogin
    with factory() as s:
        login = s.execute(select(IdentityLogin).where(
            IdentityLogin.provider == "stoa_idp", IdentityLogin.subject == "no-groups")).scalars().one()
        row = s.get(IdentityRow, login.identity_id)
        assert row.groups == []              # nothing captured
        assert row.groups_stamped_at is None  # never stamped


# --- (b) default/legacy path is byte-identical to identity_from_userinfo --------------------------

def test_callback_default_path_byte_identical(legacy_client):
    client, monkeypatch, factory = legacy_client
    from stoa.auth.oidc import identity_from_userinfo

    calls = _spy_resolve_or_link(monkeypatch)
    box: dict = {}
    _stub_token(monkeypatch, box)

    # Standard-claim userinfos with `name` present (the realistic default-login shape). Covers the
    # fail-closed email_verified coercion (bool True, string "true"/"false", absent) — each must match
    # identity_from_userinfo's (subject, email, name, email_verified) EXACTLY.
    cases = [
        {"sub": "u1", "email": "User1@Example.COM", "name": "User One"},                # absent → False
        {"sub": "u2", "email": "u2@x.io", "name": "Two", "email_verified": True},       # True
        {"sub": "u3", "email": "u3@x.io", "name": "Three", "email_verified": "true"},   # "true" → True
        {"sub": "u4", "email": "u4@x.io", "name": "Four", "email_verified": "false"},   # "false" → False
    ]
    for ui in cases:
        box["ui"] = ui
        r = client.get("/api/auth/callback", params={"state": "x", "code": "y"})
        assert "auth_error" not in r.headers["location"]

    assert len(calls) == len(cases)
    for ui, kw in zip(cases, calls):
        exp_sub, exp_email, exp_name, exp_verified = identity_from_userinfo(ui)
        assert (kw["subject"], kw["email"], kw["display_name"], kw["email_verified"]) == \
            (exp_sub, exp_email, exp_name, exp_verified)
        assert kw["provider"] == "stoa_idp"
        # Trust-email wiring pin (counterpart to the federate case): the DEFAULT/legacy connection has
        # trust-email OFF, so the callback must forward trust_email=False. Locks the security-critical
        # kwarg on the default path too — a dropped/hardcoded kwarg regression fails here.
        assert kw["trust_email"] is False


def test_callback_default_path_name_absent_keeps_security_fields_identical(legacy_client):
    """When the provider omits the `name` claim, the three SECURITY-relevant fields the login keys on
    (subject/email/email_verified) stay byte-identical to identity_from_userinfo. The display LABEL is
    the one intended, reviewed difference: ProviderPolicy falls back to the canonical email (or
    subject) rather than the raw email (or ""), a cosmetic label-only choice that never affects
    identity resolution/linking. Locked here so any future change to it is deliberate."""
    client, monkeypatch, factory = legacy_client
    from stoa.auth.oidc import identity_from_userinfo

    calls = _spy_resolve_or_link(monkeypatch)
    box = {"ui": {"sub": "n-1", "email": "Cap@Ex.COM"}}   # no `name`, uppercase email
    _stub_token(monkeypatch, box)

    r = client.get("/api/auth/callback", params={"state": "x", "code": "y"})
    assert "auth_error" not in r.headers["location"]
    kw = calls[0]
    exp_sub, exp_email, _exp_name, exp_verified = identity_from_userinfo(box["ui"])
    assert (kw["subject"], kw["email"], kw["email_verified"]) == (exp_sub, exp_email, exp_verified)
    # display label = canonical-email fallback (reviewed ProviderPolicy behavior), not the raw email.
    assert kw["display_name"] == "cap@ex.com"


# --- (c) missing subject claim → login_failed (never a 500) ---------------------------------------

def test_callback_missing_subject_claim_is_login_failed_not_500(legacy_client):
    client, monkeypatch, factory = legacy_client
    calls = _spy_resolve_or_link(monkeypatch)
    box = {"ui": {"email": "nosub@x.io", "name": "No Subject"}}   # policy.apply -> KeyError on `sub`
    _stub_token(monkeypatch, box)

    r = client.get("/api/auth/callback", params={"state": "x", "code": "y"})

    assert r.status_code == 303
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert calls == []   # the KeyError fires BEFORE resolve_or_link — it is never reached
