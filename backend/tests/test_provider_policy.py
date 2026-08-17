"""Per-connection OIDC claim-policy (foundation module).

Pure logic: read env → build per-slug ProviderPolicy; policy.apply(userinfo) → NormalizedClaims.
No DB, no registry, no callback. These tests pin the SECURITY-load-bearing behavior:
- trust_email defaults OFF,
- verified coercion runs on the CANONICALIZED email (a whitespace-only email must NOT coerce),
- claim NAMES are per-connection remappable (some IdPs put email/subject/groups under odd keys)."""
from __future__ import annotations

from stoa.auth.provider_policy import ProviderPolicy, build_policies


def test_defaults_when_no_env(monkeypatch):
    # No per-slug env set → the standard OIDC claim names, trust_email OFF (fail-closed default).
    for suffix in ("EMAIL_CLAIM", "SUBJECT_CLAIM", "NAME_CLAIM", "GROUPS_CLAIM", "TRUST_EMAIL",
                   "EMAIL_DOMAINS"):
        monkeypatch.delenv(f"STOA_AUTH_OIDC_OKTA_{suffix}", raising=False)
    policy = build_policies(["okta"])["okta"]
    assert policy.email_claim == "email"
    assert policy.subject_claim == "sub"
    assert policy.name_claim == "name"
    # Group CAPTURE is strictly opt-in — groups_claim defaults to None (unset), so a vanilla-OIDC
    # deployment whose IdP emits a standard `groups` claim does NOT start snapshotting group data.
    assert policy.groups_claim is None
    assert policy.trust_email is False
    assert policy.email_domains == ()  # no owned-domain list until an operator declares one


def test_custom_claim_names_and_trust(monkeypatch):
    monkeypatch.setenv("STOA_AUTH_OIDC_FED_EMAIL_CLAIM", "mail")
    monkeypatch.setenv("STOA_AUTH_OIDC_FED_SUBJECT_CLAIM", "guid")
    monkeypatch.setenv("STOA_AUTH_OIDC_FED_GROUPS_CLAIM", "roles")
    monkeypatch.setenv("STOA_AUTH_OIDC_FED_TRUST_EMAIL", "true")
    policy = build_policies(["fed"])["fed"]
    assert policy.email_claim == "mail"
    assert policy.subject_claim == "guid"
    assert policy.name_claim == "name"  # left unset → default
    assert policy.groups_claim == "roles"
    assert policy.trust_email is True


def test_email_domains_defaults_empty_and_reads_env(monkeypatch):
    # The owned-email-domain list (the boot-time trust-email gate — see test_auth_trust_email_guards,
    # and the coercion scope in apply()) defaults EMPTY and is read per-connection from
    # STOA_AUTH_OIDC_<SLUG>_EMAIL_DOMAINS as a comma-separated list, lowercased + stripped, empties
    # dropped. It supersedes the old boolean email_namespace_owner capability (a domain-less bool could
    # coerce an OUT-of-namespace email to verified).
    monkeypatch.delenv("STOA_AUTH_OIDC_FED_EMAIL_DOMAINS", raising=False)
    assert build_policies(["fed"])["fed"].email_domains == ()
    monkeypatch.setenv("STOA_AUTH_OIDC_FED_EMAIL_DOMAINS", " Corp.IO , Amazon.com ,, ")
    # lowercased, stripped, empty entries dropped, order preserved.
    assert build_policies(["fed"])["fed"].email_domains == ("corp.io", "amazon.com")


def test_apply_maps_claims_and_coerces_on_canonical_email():
    policy = ProviderPolicy(email_claim="mail", subject_claim="guid", name_claim="cn",
                            groups_claim="roles", trust_email=True, email_domains=("corp.io",))
    claims = policy.apply({"guid": "G1", "mail": "  Alice@Corp.IO ", "cn": "Alice",
                           "roles": ["a", "b"]})
    assert claims.subject == "G1"
    assert claims.email == "alice@corp.io"  # canonicalized (lowercased + stripped)
    assert claims.email_verified is True  # trust_email coerced an IN-DOMAIN non-empty canonical email
    assert claims.groups == ["a", "b"]


def test_trust_email_does_not_coerce_whitespace_only_email():
    # SECURITY: canonical_email("   ") == "" → trust_email must NOT coerce a whitespace-only email
    # (no `@`, empty → _email_in_domains is False regardless of the owned-domain list).
    policy = ProviderPolicy(trust_email=True, email_domains=("corp.io",))
    claims = policy.apply({"sub": "S", "email": "   "})
    assert claims.email == ""
    assert claims.email_verified is False


def test_trust_email_coerces_only_in_domain_email():
    # SECURITY (red-team A): trust-email coerces email_verified=true ONLY when the canonical email's
    # domain is in the connection's owned-domain list. An IN-domain address is coerced verified.
    policy = ProviderPolicy(trust_email=True, email_domains=("corp.io",))
    assert policy.apply({"sub": "S", "email": "alice@corp.io"}).email_verified is True


def test_trust_email_does_not_coerce_out_of_domain_email():
    # SECURITY (red-team A — the fix): an OUT-of-namespace email on a trust-email connection is NOT
    # coerced; it stays at the IdP's asserted email_verified (here absent → False, fail-closed). This
    # closes the invite-merge/link-takeover at the coercion source — a foreign-domain address can no
    # longer be handed a verified identity it never proved.
    policy = ProviderPolicy(trust_email=True, email_domains=("corp.io",))
    assert policy.apply({"sub": "S", "email": "attacker@evil.com"}).email_verified is False


def test_trust_email_out_of_domain_still_honors_idp_asserted_verification():
    # trust-email only ever ADDS verification, never removes: an OUT-of-domain email that the IdP
    # ITSELF asserts verified stays verified (the coercion is an OR, not an override).
    policy = ProviderPolicy(trust_email=True, email_domains=("corp.io",))
    claims = policy.apply({"sub": "S", "email": "x@evil.com", "email_verified": True})
    assert claims.email_verified is True


def test_trust_email_domain_match_is_case_insensitive():
    # Domain match is case-insensitive: a mixed-case address canonicalizes to a lowercase domain that
    # matches the (lowercased) owned-domain list.
    policy = ProviderPolicy(trust_email=True, email_domains=("corp.io",))
    assert policy.apply({"sub": "S", "email": "Alice@CORP.IO"}).email_verified is True


def test_trust_email_matches_last_at_segment():
    # _email_in_domains keys on the part after the LAST `@`, so an address with an embedded `@` is
    # scoped by its real domain, not a spoofable prefix.
    policy = ProviderPolicy(trust_email=True, email_domains=("corp.io",))
    # canonical "a@b@corp.io" → domain "corp.io" (in list) → coerced.
    assert policy.apply({"sub": "S", "email": "a@b@corp.io"}).email_verified is True
    # a foreign real domain with corp.io only as a prefix label is NOT matched.
    assert policy.apply({"sub": "S", "email": "user@corp.io.evil.com"}).email_verified is False


def test_trust_email_off_never_coerces_even_in_domain():
    # With trust_email OFF the owned-domain list is inert — an unasserted email stays unverified.
    policy = ProviderPolicy(trust_email=False, email_domains=("corp.io",))
    assert policy.apply({"sub": "S", "email": "alice@corp.io"}).email_verified is False


def test_provider_email_verified_claim_honored_without_trust():
    # When the IdP itself asserts email_verified, it stands even with trust_email OFF.
    policy = ProviderPolicy()
    claims = policy.apply({"sub": "S", "email": "x@y.io", "email_verified": True})
    assert claims.email_verified is True


def test_groups_claim_defaults_none_and_apply_yields_empty():
    # With no groups claim configured (the default), apply() NEVER captures group data even when
    # the IdP emits a standard `groups` claim — strictly byte-identical, opt-in. No crash on the
    # unconfigured (None) claim.
    policy = ProviderPolicy()
    assert policy.groups_claim is None
    assert policy.apply({"sub": "S", "groups": ["eng", "admins"]}).groups == []


def test_groups_comma_string_is_split_and_stripped():
    policy = ProviderPolicy(groups_claim="groups")  # capture is opt-in — configure the claim
    claims = policy.apply({"sub": "S", "groups": "a, b"})
    assert claims.groups == ["a", "b"]


def test_groups_scalar_becomes_single_element_list():
    policy = ProviderPolicy(groups_claim="groups")
    claims = policy.apply({"sub": "S", "groups": "admins"})
    # A single scalar with no comma is a one-element list.
    assert claims.groups == ["admins"]


def test_groups_missing_is_empty_list():
    # Claim CONFIGURED but the userinfo omits it → [] (distinct from the opt-in default-off above).
    policy = ProviderPolicy(groups_claim="groups")
    claims = policy.apply({"sub": "S"})
    assert claims.groups == []


def test_groups_array_elements_are_stripped():
    # The JSON-array branch of _as_list strips each element and drops empties, matching the
    # comma-string branch (and the route, which strips) — so `["  eng  "]` stores/matches as "eng".
    policy = ProviderPolicy(groups_claim="groups")
    claims = policy.apply({"sub": "S", "groups": ["  eng  ", "admins", "  ", ""]})
    assert claims.groups == ["eng", "admins"]


def test_name_falls_back_to_email_then_subject():
    # name absent → email; email absent too → subject.
    p = ProviderPolicy()
    assert p.apply({"sub": "S", "email": "x@y.io"}).name == "x@y.io"
    assert p.apply({"sub": "S"}).name == "S"
