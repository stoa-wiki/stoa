"""Fail-closed boot guards around the per-connection trust-email flag.

A red-team found a naive trust-email is exploitable: trust-email coerces `email_verified=true`, and
account-linking is keyed on a GLOBAL email, so trust-email is safe ONLY on a connection that (a) OWNS
its email namespace (a real directory, not a permissive social IdP), (b) is NOT in a pooled/multi-
tenant deployment, and (c) has a real owner allowlist. These four guards make an unsafe trust-email
config REFUSE TO BOOT (fail-closed), and — because trust-email DEFAULTS OFF — they are all inert unless
an operator explicitly turns trust-email ON.

  A. Capability gate — trust_email requires a NON-EMPTY STOA_AUTH_OIDC_<SLUG>_EMAIL_DOMAINS (the
     owned-email-domain list IS the namespace-ownership assertion, now with teeth: it also SCOPES the
     coercion in ProviderPolicy.apply). Generalizes the old `slug=="github"` string reject: GitHub /
     GHE / any permissive IdP / the legacy `stoa_idp` slug are all covered because none would declare
     an owned-domain list. (Supersedes the domain-less EMAIL_NAMESPACE_OWNER boolean, red-team A.)
  B. Owner-allowlist required — trust_email with an EMPTY STOA_AUTH_OWNER_EMAILS refuses (else the
     first login through this IdP silently becomes instance owner).
  C. Managed refusal — a pooled/managed deployment (a custom identity provisioner installed) with
     trust_email on ANY connection refuses to boot.
  D. Multi-provider issuer relaxation — a non-empty STOA_AUTH_OIDC_PROVIDERS satisfies the oidc
     "issuer present" requirement (a Federate-only deploy boots without a legacy STOA_AUTH_OIDC_ISSUER),
     without weakening the legacy single-provider check when providers is empty. Its companion guard
     (red-team B) refuses to boot when a non-empty STOA_AUTH_OIDC_PROVIDERS filters to ZERO slugs
     (e.g. ",") — which would otherwise boot with no providers and 500 every login on names[0].
"""
from __future__ import annotations

import pytest

import stoa.auth.bootstrap as bootstrap
from stoa.auth.config import AuthMisconfigured, validate_auth_config
from stoa.config import Settings


@pytest.fixture(autouse=True)
def _non_managed(monkeypatch):
    """Default every test to a NON-managed (single-tenant) engine — no custom identity provisioner
    installed — so guard C is inert unless a test explicitly installs one. Restored automatically."""
    monkeypatch.setattr(bootstrap, "_identity_provisioner", None, raising=False)


def _federate_env(monkeypatch, *, trust: bool, email_domains: str = "") -> None:
    """Configure a single `federate` OIDC connection in the environment (multi-provider path), with
    optional trust-email + an owned-email-domain list (the namespace-ownership assertion that gates
    trust-email at boot AND scopes its coercion). Also clears the legacy STOA_AUTH_OIDC_ISSUER so the
    Federate-only path is exercised on its own (guard D)."""
    monkeypatch.delenv("STOA_AUTH_OIDC_ISSUER", raising=False)
    monkeypatch.setenv("STOA_AUTH_OIDC_FEDERATE_ISSUER", "https://federate.example.com")
    monkeypatch.setenv("STOA_AUTH_OIDC_FEDERATE_CLIENT_ID", "fedclient")
    if trust:
        monkeypatch.setenv("STOA_AUTH_OIDC_FEDERATE_TRUST_EMAIL", "true")
    else:
        monkeypatch.delenv("STOA_AUTH_OIDC_FEDERATE_TRUST_EMAIL", raising=False)
    if email_domains:
        monkeypatch.setenv("STOA_AUTH_OIDC_FEDERATE_EMAIL_DOMAINS", email_domains)
    else:
        monkeypatch.delenv("STOA_AUTH_OIDC_FEDERATE_EMAIL_DOMAINS", raising=False)


def _federate_settings(*, owner_emails: str = "") -> Settings:
    """A Federate-only multi-provider oidc config that clears every OTHER boot guard (session secret,
    https redirect, buildable registry) so a test isolates the trust-email guard under exercise."""
    return Settings(
        auth_mode="oidc",
        auth_session_secret="x" * 32,
        auth_oidc_providers="federate",
        auth_oidc_redirect_url="https://app.example.com/api/auth/callback",
        auth_owner_emails=owner_emails,
    )


# --- default-off inertness --------------------------------------------------------------------------

def test_trust_email_default_off_boots(monkeypatch):
    # No trust-email env anywhere → all four guards inert; the Federate-only oidc config boots.
    _federate_env(monkeypatch, trust=False)
    validate_auth_config(_federate_settings())


# --- Guard A: capability gate -----------------------------------------------------------------------

def test_guard_A_trust_email_without_email_domains_refuses(monkeypatch):
    # trust_email ON but the connection declares NO owned-email-domain list → fail closed.
    # Owner allowlist set + non-managed so ONLY guard A can fire.
    _federate_env(monkeypatch, trust=True, email_domains="")
    with pytest.raises(AuthMisconfigured) as exc:
        validate_auth_config(_federate_settings(owner_emails="owner@corp.io"))
    assert "EMAIL_DOMAINS" in str(exc.value)


def test_guard_A_email_domains_plus_allowlist_boots(monkeypatch):
    # Correctly configured trust-email: an owned-domain list + non-empty owner allowlist,
    # non-managed → boots.
    _federate_env(monkeypatch, trust=True, email_domains="corp.io")
    validate_auth_config(_federate_settings(owner_emails="owner@corp.io"))


# --- Guard B: owner-allowlist required --------------------------------------------------------------

def test_guard_B_trust_email_with_empty_owner_allowlist_refuses(monkeypatch):
    # trust_email + owned-domain list (A passes) but STOA_AUTH_OWNER_EMAILS empty → fail closed:
    # otherwise the first login through this IdP silently becomes instance owner.
    _federate_env(monkeypatch, trust=True, email_domains="corp.io")
    with pytest.raises(AuthMisconfigured) as exc:
        validate_auth_config(_federate_settings(owner_emails=""))
    assert "STOA_AUTH_OWNER_EMAILS" in str(exc.value)


# --- Guard C: managed / pooled refusal --------------------------------------------------------------

def test_guard_C_managed_refuses_trust_email(monkeypatch):
    # A custom identity provisioner installed == a pooled/managed deployment. trust_email on ANY
    # connection must refuse to boot, EVEN when namespace-owner + owner allowlist are set (in a pooled
    # deployment a connection can never safely own the global email namespace across tenants).
    monkeypatch.setattr(bootstrap, "_identity_provisioner", lambda session, ident: None)
    _federate_env(monkeypatch, trust=True, email_domains="corp.io")
    with pytest.raises(AuthMisconfigured) as exc:
        validate_auth_config(_federate_settings(owner_emails="owner@corp.io"))
    msg = str(exc.value).lower()
    assert "pooled" in msg or "managed" in msg or "multi-tenant" in msg


def test_guard_C_managed_without_trust_email_boots(monkeypatch):
    # A managed deployment (provisioner installed) with NO trust-email connection is fine — the guards
    # only bite when trust-email is turned on.
    monkeypatch.setattr(bootstrap, "_identity_provisioner", lambda session, ident: None)
    _federate_env(monkeypatch, trust=False)
    validate_auth_config(_federate_settings())


# --- Guard D: multi-provider issuer relaxation ------------------------------------------------------

def test_guard_D_federate_only_boots_without_legacy_issuer(monkeypatch):
    # STOA_AUTH_OIDC_PROVIDERS=federate + NO legacy STOA_AUTH_OIDC_ISSUER satisfies the oidc
    # "issuer present" requirement (the Federate-only deploy shape).
    _federate_env(monkeypatch, trust=False)
    s = _federate_settings()
    assert s.auth_oidc_issuer == ""  # genuinely no legacy issuer
    validate_auth_config(s)


def test_guard_D_legacy_single_provider_check_not_weakened(monkeypatch):
    # Empty providers AND empty legacy issuer must STILL fail closed (the relaxation must not weaken
    # the legacy single-provider requirement).
    monkeypatch.delenv("STOA_AUTH_OIDC_ISSUER", raising=False)
    with pytest.raises(AuthMisconfigured) as exc:
        validate_auth_config(Settings(
            auth_mode="oidc", auth_session_secret="x" * 32,
            auth_oidc_redirect_url="https://app.example.com/api/auth/callback"))
    assert "STOA_AUTH_OIDC_ISSUER" in str(exc.value)


# --- Guard D companion: zero-slug provider boot DoS (red-team B) -------------------------------------

@pytest.mark.parametrize("providers", [",", " , ", ",,", "  ,  ,  "])
def test_zero_slug_providers_refuses_to_boot(monkeypatch, providers):
    # A NON-EMPTY STOA_AUTH_OIDC_PROVIDERS that filters to ZERO slugs (only commas/whitespace) is
    # misconfig: guard D's raw ".strip()" truthiness would skip the legacy-issuer requirement, yet
    # provider_names() parses it to [] → build_registry's loop is empty → the instance boots with NO
    # providers and 500s every login on names[0]. Fail closed at boot instead. Also clear the legacy
    # issuer so the ONLY thing that could satisfy "issuer present" is the (empty) parsed provider list.
    monkeypatch.delenv("STOA_AUTH_OIDC_ISSUER", raising=False)
    with pytest.raises(AuthMisconfigured) as exc:
        validate_auth_config(Settings(
            auth_mode="oidc", auth_session_secret="x" * 32,
            auth_oidc_providers=providers,
            auth_oidc_redirect_url="https://app.example.com/api/auth/callback"))
    assert "STOA_AUTH_OIDC_PROVIDERS" in str(exc.value)


def test_valid_non_empty_providers_still_boots(monkeypatch):
    # A providers string that DOES parse to a slug still boots (the zero-slug guard must not regress
    # the Federate-only happy path).
    _federate_env(monkeypatch, trust=False)
    validate_auth_config(_federate_settings())
