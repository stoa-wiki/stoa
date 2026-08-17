"""Multi-provider OIDC registry. Unit tests of provider_names + registry
construction — the real end-to-end login is an acceptance check (needs a live IdP)."""
from __future__ import annotations

import pytest

from stoa.config import Settings


def test_provider_names_empty_is_legacy_single():
    assert __import__("stoa.auth.providers_registry", fromlist=["provider_names"]).provider_names(
        Settings()) == ["stoa_idp"]


def test_provider_names_splits_and_trims():
    from stoa.auth.providers_registry import provider_names
    s = Settings(auth_oidc_providers=" google , okta ,")
    assert provider_names(s) == ["google", "okta"]


def test_build_oauth_backward_compat_registers_stoa_idp():
    # Empty providers → the single legacy stoa_idp client, exactly as before (existing callers/tests).
    from stoa.auth.oidc import build_oauth
    oauth = build_oauth(Settings(auth_oidc_issuer="https://idp", auth_oidc_client_id="c"))
    client = oauth.create_client("stoa_idp")
    assert client is not None
    assert client.client_id == "c"


def test_build_registry_registers_each_configured_provider(monkeypatch):
    from stoa.auth.providers_registry import build_registry
    monkeypatch.setenv("STOA_AUTH_OIDC_GOOGLE_ISSUER", "https://accounts.google.com")
    monkeypatch.setenv("STOA_AUTH_OIDC_GOOGLE_CLIENT_ID", "gid")
    monkeypatch.setenv("STOA_AUTH_OIDC_GOOGLE_CLIENT_SECRET", "gsecret")
    monkeypatch.setenv("STOA_AUTH_OIDC_OKTA_ISSUER", "https://acme.okta.com")
    monkeypatch.setenv("STOA_AUTH_OIDC_OKTA_CLIENT_ID", "oid")
    oauth = build_registry(Settings(auth_oidc_providers="google,okta"))
    assert oauth.create_client("google").client_id == "gid"
    assert oauth.create_client("okta").client_id == "oid"


def test_github_slug_no_longer_name_rejected_but_fails_closed_unconfigured():
    # The `slug=="github"` string reject was REMOVED: the unverified-email takeover vector is
    # now closed structurally (fail-closed email_verified + the boot-gated, capability-fenced
    # trust-email flag — see test_auth_trust_email_guards), which generalizes to ANY permissive slug,
    # not just the literal "github". An UNCONFIGURED github slug still fails closed here — via the
    # generic missing-issuer/client-id guard, not a per-name check.
    from stoa.auth.providers_registry import build_registry, ProviderConfigError
    with pytest.raises(ProviderConfigError) as exc:
        build_registry(Settings(auth_oidc_providers="github"))
    msg = str(exc.value)
    assert "github" in msg and "STOA_AUTH_OIDC_GITHUB_ISSUER" in msg


def test_permissive_slug_with_valid_oidc_config_registers(monkeypatch):
    # With the name-reject gone, a permissive slug that IS given a valid OIDC issuer/client-id
    # registers like any other connection (its trust-email is default-OFF, so its email_verified stays
    # fail-closed — no takeover). The trust-email danger is fenced at BOOT by the config guards, not by
    # refusing to build the client.
    from stoa.auth.providers_registry import build_registry
    monkeypatch.setenv("STOA_AUTH_OIDC_GITHUB_ISSUER", "https://token.actions.example.com")
    monkeypatch.setenv("STOA_AUTH_OIDC_GITHUB_CLIENT_ID", "ghid")
    oauth = build_registry(Settings(auth_oidc_providers="github"))
    assert oauth.create_client("github").client_id == "ghid"


def test_missing_provider_config_raises():
    # A configured slug with no issuer/client-id in the environment fails closed with guidance,
    # rather than registering a half-built client that 500s at login time.
    from stoa.auth.providers_registry import build_registry, ProviderConfigError
    with pytest.raises(ProviderConfigError):
        build_registry(Settings(auth_oidc_providers="ghostprovider"))


def test_reserved_stoa_idp_slug_in_multiprovider_raises(monkeypatch):
    # L7: `stoa_idp` is the RESERVED legacy single-provider slug. On the NON-EMPTY multi-provider
    # path it must be rejected at boot — routing a 2nd IdP through that slug would send it down the
    # legacy raw-subject 1c adoption in linking.py (get_identity_by_subject(subject) for stoa_idp),
    # which is only safe for the single legacy provider (raw `sub` is unique only WITHIN a provider).
    # Fail-closed at boot, matching the github rejection.
    from stoa.auth.providers_registry import build_registry, ProviderConfigError
    monkeypatch.setenv("STOA_AUTH_OIDC_GOOGLE_ISSUER", "https://accounts.google.com")
    monkeypatch.setenv("STOA_AUTH_OIDC_GOOGLE_CLIENT_ID", "gid")
    # Give stoa_idp VALID env config too, so the ONLY thing that can reject it is the reserved-slug
    # guard — not the missing-issuer path (whose message ALSO mentions stoa_idp). Without the guard,
    # this would register stoa_idp as a 2nd provider and NOT raise → the test fails first.
    monkeypatch.setenv("STOA_AUTH_OIDC_STOA_IDP_ISSUER", "https://accounts.google.com")
    monkeypatch.setenv("STOA_AUTH_OIDC_STOA_IDP_CLIENT_ID", "sid")
    with pytest.raises(ProviderConfigError) as exc:
        build_registry(Settings(auth_oidc_providers="google,stoa_idp"))
    assert "stoa_idp" in str(exc.value) and "reserved" in str(exc.value)


def test_reserved_stoa_idp_slug_is_case_folded(monkeypatch):
    # L7 hardening (re-attack follow-up): the reserved-slug guard must match what it CLAIMS to
    # reserve. A mixed-case variant like "Stoa_Idp" is already harmless (linking.py's step-1c
    # raw-subject adoption is gated on exact provider == "stoa_idp"), but the boot guard should
    # case-fold so it rejects the reserved slug regardless of case — clarity + defense-in-depth.
    from stoa.auth.providers_registry import build_registry, ProviderConfigError
    monkeypatch.setenv("STOA_AUTH_OIDC_GOOGLE_ISSUER", "https://accounts.google.com")
    monkeypatch.setenv("STOA_AUTH_OIDC_GOOGLE_CLIENT_ID", "gid")
    # Valid env for the mixed-case slug too, so ONLY the reserved-slug guard can reject it.
    monkeypatch.setenv("STOA_AUTH_OIDC_STOA_IDP_ISSUER", "https://accounts.google.com")
    monkeypatch.setenv("STOA_AUTH_OIDC_STOA_IDP_CLIENT_ID", "sid")
    with pytest.raises(ProviderConfigError) as exc:
        build_registry(Settings(auth_oidc_providers="google,Stoa_Idp"))
    assert "stoa_idp" in str(exc.value) and "reserved" in str(exc.value)


def test_empty_providers_path_still_registers_stoa_idp():
    # L7 regression: the EMPTY-providers legacy path (which registers stoa_idp explicitly, OUTSIDE
    # the multi-provider loop) must be UNAFFECTED — it still builds and exposes .stoa_idp.
    from stoa.auth.providers_registry import build_registry
    oauth = build_registry(Settings(auth_oidc_issuer="https://idp", auth_oidc_client_id="c"))
    assert oauth.create_client("stoa_idp").client_id == "c"
