"""Security-critical: scope the verified-email account-linking so a trust-email connection
can't seize an identity another provider created (Attack 1, OSS), and a new signup can't link into
an existing tenant under a provisioner (Attack 3, managed).

Step 2 of resolve_or_link ("verified-email link") gets two FAIL-CLOSED gates. Step 2 is SKIPPED — so
resolution falls through to a FRESH identity (Step 3), never seizes another — when EITHER
  (1) a per-signup identity provisioner is installed (managed: per-signup tenant → NO legitimate
      cross-subject email link exists), OR
  (2) the ASSERTING login's connection is a trust-email connection (trust_email=True): it vouches only
      for its OWN namespace's subjects and must never auto-link cross-provider into an identity a
      DIFFERENT provider verified.
Both gates default inert (no provisioner + trust_email=False), so the deployed OSS single-tenant,
single-provider, no-trust-email path is byte-identical to before — proven by the last two tests.
"""
from __future__ import annotations

import pytest


@pytest.fixture()
def installed_provisioner():
    """Simulate a managed/pooled deployment: install a per-subject identity provisioner on the
    bootstrap global, then RESTORE the previous value after so no other test is polluted. The
    provisioner mirrors the managed contract (per-subject fresh identity, never instance-owner)."""
    from stoa.auth import bootstrap
    from stoa.auth.bootstrap import claim_or_load_identity

    prev = bootstrap._identity_provisioner

    def _prov(session, ident):
        return claim_or_load_identity(session, ident, owner_eligible=False)

    bootstrap.set_identity_provisioner(_prov)
    try:
        yield
    finally:
        bootstrap.set_identity_provisioner(prev)


# --- Attack 1 (OSS): a trust-email connection must NOT link across providers ----------------------

def test_trust_email_login_does_NOT_link_across_providers(db_session):
    from stoa.auth.linking import resolve_or_link
    from stoa.models import Brain, Identity as IdentityRow
    # Victim identity created by a DIFFERENT provider "g" with a genuinely verified email.
    victim = resolve_or_link(db_session, provider="g", subject="vic", email="victim@corp.io",
                             email_verified=True, display_name="Victim"); db_session.flush()
    # Victim owns a brain — ownership must survive the attack untouched.
    brain = Brain(name="victim-brain", owner_id=victim.id); db_session.add(brain); db_session.flush()
    bid = brain.id
    # Attacker logs in via a TRUST-EMAIL connection "f", asserting the victim's email (email_verified
    # is operator-influenceable for a trust-email connection). The gate must refuse the cross-link.
    atk = resolve_or_link(db_session, provider="f", subject="atk", email="victim@corp.io",
                          email_verified=True, trust_email=True, display_name="atk"); db_session.flush()
    assert atk.id != victim.id            # NOT seized — a fresh identity
    assert atk.subject == "f|atk"         # brand-new identity keyed on the asserting login
    # Victim's identity + brain ownership are untouched.
    assert db_session.get(IdentityRow, victim.id).email == "victim@corp.io"
    assert db_session.get(Brain, bid).owner_id == victim.id


# --- Attack 3 (managed): under a provisioner, a matching verified email must NOT cross-link --------

def test_step2_skipped_when_provisioner_installed(db_session, installed_provisioner):
    from stoa.auth.linking import resolve_or_link
    from stoa.models import Identity as IdentityRow, IdentityLogin
    # An existing tenant's identity (created by provider "g", verified email).
    victim = IdentityRow(subject="g|vic", email="victim@corp.io", display_name="Victim")
    db_session.add(victim); db_session.flush()
    db_session.add(IdentityLogin(identity_id=victim.id, provider="g", subject="vic",
                                 email="victim@corp.io")); db_session.flush()
    # A NEW signup — honest verified email that MATCHES the existing tenant, NO trust_email — but a
    # provisioner is installed (managed). Step 2 must be skipped → a fresh per-subject identity.
    got = resolve_or_link(db_session, provider="h", subject="new", email="victim@corp.io",
                          email_verified=True, display_name="New"); db_session.flush()
    assert got.id != victim.id
    assert got.subject == "h|new"         # provisioned fresh per subject — no cross-tenant link


# --- the accepted honest multi-provider link is PRESERVED (we didn't over-restrict) ---------------

def test_default_multiprovider_verified_email_link_STILL_WORKS(db_session):
    # NO provisioner, trust_email=False, honest providers with a genuinely verified matching email →
    # Step 2 STILL links (the multi-provider same-person link the operator opted into).
    from stoa.auth.linking import resolve_or_link
    a = resolve_or_link(db_session, provider="google", subject="g|1", email="sam@x.io",
                        email_verified=True, trust_email=False, display_name="Sam"); db_session.flush()
    b = resolve_or_link(db_session, provider="okta", subject="o|9", email="sam@x.io",
                        email_verified=True, trust_email=False, display_name="Sam"); db_session.flush()
    assert a.id == b.id  # linked — Step 2 preserved for the honest non-trust-email case


# --- the deployed OSS single-provider path is byte-identical ---------------------------------------

def test_default_single_provider_path_unchanged(db_session):
    # The deployed shape: legacy stoa_idp, no provisioner, no trust_email. Resolves EXACTLY as before —
    # first verified login owns the instance; a repeat is idempotent (same identity, one login row).
    from stoa.auth.linking import resolve_or_link
    from stoa.models import IdentityLogin
    a = resolve_or_link(db_session, provider="stoa_idp", subject="sub-1", email="op@x.io",
                        email_verified=True, display_name="Op"); db_session.flush()
    a2 = resolve_or_link(db_session, provider="stoa_idp", subject="sub-1", email="op@x.io",
                         email_verified=True, display_name="Op"); db_session.flush()
    assert a.id == a2.id
    assert a.is_owner is True
    assert db_session.query(IdentityLogin).filter_by(provider="stoa_idp", subject="sub-1").count() == 1
