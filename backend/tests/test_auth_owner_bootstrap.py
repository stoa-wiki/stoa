"""Owner-bootstrap hardening: operator-designated owner + verified-email owner-claim.

Industry-standard fix (GitLab root-at-install / Discourse admin-email / Sentry createuser): the
FIRST identity to log in must NOT automatically become the instance owner regardless of email
verification ("trust on first use"). Owner-eligibility is now a POLICY the caller decides:
  - the login's email must be VERIFIED (closes the verification-agnostic gap), AND
  - if STOA_AUTH_OWNER_EMAILS is set, the login's canonical email must be on that allowlist.
Empty allowlist = the zero-config default: the first VERIFIED login becomes owner (open-signup
deployments MUST set the allowlist). An INELIGIBLE caller is created as a NORMAL user; the instance
simply has NO owner yet until an ELIGIBLE identity logs in (fail-closed — never crown the ineligible,
and never brick — the first eligible login claims ownership even if ineligible rows preceded it).
"""
from __future__ import annotations

from stoa.auth.bootstrap import _email_allowed, claim_or_load_identity, owner_allowlist
from stoa.auth.identity import Identity
from stoa.config import Settings
from stoa.models import Identity as IdentityRow
from stoa.repository_auth import count_owners


def _settings(**kw):
    return Settings(_env_file=None, **kw)


# --- allowlist helpers ------------------------------------------------------------------------------

def test_owner_allowlist_parses_and_canonicalizes():
    s = _settings(auth_owner_emails=" A@B.io , c@d.io ,, ")
    assert owner_allowlist(s) == {"a@b.io", "c@d.io"}   # lower+strip, empties dropped
    assert owner_allowlist(_settings()) == set()        # empty config → empty set
    assert owner_allowlist(None) == set()               # tolerant of None (test/legacy callers)


def test_email_allowed_empty_allowlist_allows_all():
    assert _email_allowed(_settings(), "anyone@x.io") is True


def test_email_allowed_nonempty_only_listed_canonicalized():
    s = _settings(auth_owner_emails="boss@x.io")
    assert _email_allowed(s, "Boss@X.io") is True       # case-folded match
    assert _email_allowed(s, " boss@x.io ") is True     # whitespace-trimmed match
    assert _email_allowed(s, "rando@x.io") is False      # not listed → not eligible


# --- claim_or_load_identity: owner_eligible gate + "no owner until eligible" -----------------------

def test_claim_owner_eligible_defaults_true(db_session):
    # Default owner_eligible=True keeps existing direct callers/tests byte-identical.
    a = claim_or_load_identity(db_session, Identity(subject="s|a", email="a@x.io", source="oidc"))
    db_session.flush()
    assert a.is_owner is True


def test_claim_owner_eligible_false_defers_ownership_until_eligible(db_session):
    # An ineligible first caller is created as a NORMAL user; the instance has NO owner yet. A later
    # ELIGIBLE caller then claims ownership even though a row already exists (never bricked).
    a = claim_or_load_identity(db_session, Identity(subject="s|a", email="a@x.io", source="oidc"),
                               owner_eligible=False)
    db_session.flush()
    assert a.is_owner is False
    assert count_owners(db_session) == 0
    b = claim_or_load_identity(db_session, Identity(subject="s|b", email="b@x.io", source="oidc"),
                               owner_eligible=True)
    db_session.flush()
    assert b.is_owner is True


# --- OIDC path (resolve_or_link) — the login knows email_verified --------------------------------

def test_empty_allowlist_verified_first_login_becomes_owner(db_session):
    # Regression (minus the loophole): zero-config, a VERIFIED first login is the owner.
    from stoa.auth.linking import resolve_or_link
    row = resolve_or_link(db_session, provider="google", subject="g|1", email="owner@corp.io",
                          email_verified=True, display_name="Owner", settings=_settings())
    db_session.flush()
    assert row.is_owner is True


def test_empty_allowlist_unverified_first_login_not_owner(db_session):
    # KEY fail-first #1: closes the verification-agnostic gap — an UNVERIFIED first login is NOT
    # crowned (today's TOFU crowns it). Fix A still applies: unverified stores email="".
    from stoa.auth.linking import resolve_or_link
    row = resolve_or_link(db_session, provider="google", subject="g|1", email="owner@corp.io",
                          email_verified=False, display_name="Owner", settings=_settings())
    db_session.flush()
    assert row.is_owner is False
    assert db_session.get(IdentityRow, row.id).email == ""


def test_allowlist_listed_verified_email_becomes_owner(db_session):
    from stoa.auth.linking import resolve_or_link
    s = _settings(auth_owner_emails="owner@corp.io")
    row = resolve_or_link(db_session, provider="google", subject="g|1", email="owner@corp.io",
                          email_verified=True, display_name="Owner", settings=s)
    db_session.flush()
    assert row.is_owner is True


def test_allowlist_nonlisted_first_not_owner_then_listed_claims(db_session):
    # KEY fail-first #2: a NON-listed (but verified) first login must NOT be crowned (today it would
    # be). The instance stays owner-less until the DESIGNATED operator logs in and claims ownership.
    from stoa.auth.linking import resolve_or_link
    s = _settings(auth_owner_emails="owner@corp.io")
    rando = resolve_or_link(db_session, provider="google", subject="g|rando", email="rando@corp.io",
                            email_verified=True, display_name="Rando", settings=s)
    db_session.flush()
    assert rando.is_owner is False
    assert count_owners(db_session) == 0            # no owner yet (fail-closed, safe)
    owner = resolve_or_link(db_session, provider="okta", subject="o|owner", email="owner@corp.io",
                            email_verified=True, display_name="Owner", settings=s)
    db_session.flush()
    assert owner.is_owner is True and owner.id != rando.id


def test_allowlist_canonicalizes_case_and_whitespace(db_session):
    from stoa.auth.linking import resolve_or_link
    s = _settings(auth_owner_emails=" Owner@Corp.io ")
    row = resolve_or_link(db_session, provider="google", subject="g|1", email="owner@corp.io",
                          email_verified=True, display_name="Owner", settings=s)
    db_session.flush()
    assert row.is_owner is True


def test_unverified_listed_email_still_not_owner(db_session):
    # The VERIFIED gate is AND-ed with the allowlist: a listed email that is UNVERIFIED is still not
    # owner (proxy has no verification claim, but OIDC does — and we require it).
    from stoa.auth.linking import resolve_or_link
    s = _settings(auth_owner_emails="owner@corp.io")
    row = resolve_or_link(db_session, provider="google", subject="g|1", email="owner@corp.io",
                          email_verified=False, display_name="Owner", settings=s)
    db_session.flush()
    assert row.is_owner is False


def test_resolve_or_link_without_settings_defaults_to_zero_config(db_session):
    # Back-compat: existing callers/tests that pass no settings get the empty-allowlist default
    # (eligible == email_verified), so a verified first login is still the owner.
    from stoa.auth.linking import resolve_or_link
    row = resolve_or_link(db_session, provider="google", subject="g|1", email="a@x.io",
                          email_verified=True, display_name="A")
    db_session.flush()
    assert row.is_owner is True


# --- step-1 self-relogin owner-claim (Ordering-B recovery) ---------------------------------------
#
# The designated operator logs in UNVERIFIED first (Fix A → is_owner False, email=""), then re-logs
# in VERIFIED on the SAME (provider, subject). That verified relogin hits the step-1 exact-login
# branch, which must ALSO claim the still-empty owner slot — otherwise the operator is stranded a
# non-owner and a later different-provider login links into that owner-less row forever. Symmetric
# with the step-1 invite-merge recovery: same human (exact provider+subject), verified, empty slot.

def test_step1_verified_relogin_claims_empty_owner_slot(db_session):
    # Ordering-B repro (fail-first): unverified-first on google|X → is_owner False, email=""; the SAME
    # google|X re-logs in VERIFIED (empty allowlist) → claims the empty owner slot. On current code
    # the verified relogin early-returns WITHOUT claiming, so is_owner stays False.
    from stoa.auth.linking import resolve_or_link
    r1 = resolve_or_link(db_session, provider="google", subject="g|op", email="op@corp.io",
                         email_verified=False, display_name="Op", settings=_settings())
    db_session.flush()
    assert r1.is_owner is False and db_session.get(IdentityRow, r1.id).email == ""
    assert count_owners(db_session) == 0                       # no owner yet
    r2 = resolve_or_link(db_session, provider="google", subject="g|op", email="op@corp.io",
                         email_verified=True, display_name="Op", settings=_settings())
    db_session.flush()
    assert r2.id == r1.id                                      # same human, same row
    assert r2.is_owner is True                                 # claimed the empty owner slot
    assert db_session.get(IdentityRow, r2.id).email == "op@corp.io"   # email upgraded (unchanged)


def test_step1_verified_relogin_claims_owner_when_on_allowlist(db_session):
    # With a non-empty allowlist, the self-relogin claims ownership ONLY when the relogin email is on
    # the allowlist (the designated operator).
    from stoa.auth.linking import resolve_or_link
    s = _settings(auth_owner_emails="op@corp.io")
    resolve_or_link(db_session, provider="google", subject="g|op", email="op@corp.io",
                    email_verified=False, display_name="Op", settings=s); db_session.flush()
    r2 = resolve_or_link(db_session, provider="google", subject="g|op", email="op@corp.io",
                         email_verified=True, display_name="Op", settings=s); db_session.flush()
    assert r2.is_owner is True


def test_step1_verified_relogin_not_on_allowlist_does_not_claim(db_session):
    # A non-empty allowlist that does NOT list the relogin email → NOT eligible → no owner-claim, the
    # instance stays owner-less (fail-closed).
    from stoa.auth.linking import resolve_or_link
    s = _settings(auth_owner_emails="boss@corp.io")
    resolve_or_link(db_session, provider="google", subject="g|rando", email="rando@corp.io",
                    email_verified=False, display_name="Rando", settings=s); db_session.flush()
    r2 = resolve_or_link(db_session, provider="google", subject="g|rando", email="rando@corp.io",
                         email_verified=True, display_name="Rando", settings=s); db_session.flush()
    assert r2.is_owner is False
    assert count_owners(db_session) == 0


def test_step1_verified_relogin_does_not_create_second_owner(db_session):
    # Defense-in-depth on top of uq_identities_single_owner: if an owner ALREADY exists, a verified
    # self-relogin of a DIFFERENT identity must NOT flip (count_owners != 0), so no second owner is
    # ever attempted (and the txn is never poisoned by an IntegrityError).
    from stoa.auth.linking import resolve_or_link
    owner = IdentityRow(subject="seed|owner", email="owner@corp.io", display_name="Owner",
                        is_owner=True)
    db_session.add(owner); db_session.flush()
    resolve_or_link(db_session, provider="google", subject="g|op", email="op@corp.io",
                    email_verified=False, display_name="Op", settings=_settings()); db_session.flush()
    r2 = resolve_or_link(db_session, provider="google", subject="g|op", email="op@corp.io",
                         email_verified=True, display_name="Op", settings=_settings()); db_session.flush()
    assert r2.is_owner is False              # empty-slot guard held — no second owner
    assert count_owners(db_session) == 1     # still exactly the seeded owner


def test_step1_unverified_relogin_never_claims_owner(db_session):
    # The owner-claim is gated by email_verified: unverified-first then unverified-AGAIN on the same
    # subject must NEVER claim ownership (an unverified assertion must not crown anyone).
    from stoa.auth.linking import resolve_or_link
    resolve_or_link(db_session, provider="google", subject="g|op", email="op@corp.io",
                    email_verified=False, display_name="Op", settings=_settings()); db_session.flush()
    r2 = resolve_or_link(db_session, provider="google", subject="g|op", email="op@corp.io",
                         email_verified=False, display_name="Op", settings=_settings()); db_session.flush()
    assert r2.is_owner is False
    assert count_owners(db_session) == 0


# --- proxy path (deps._persisted) — no verification claim; allowlist is the gate -----------------

def test_proxy_empty_allowlist_first_caller_owner(db_session):
    # Unchanged: the proxy guard vouches for provenance, so an empty allowlist makes the first proxy
    # caller the owner (today's behavior).
    from stoa.auth.deps import _persisted
    got = _persisted(db_session, Identity(subject="proxy|u@x.io", email="u@x.io",
                                          display_name="u", source="proxy"), _settings())
    db_session.flush()
    assert got.is_owner is True


def test_proxy_allowlist_nonlisted_not_owner_listed_owner(db_session):
    from stoa.auth.deps import _persisted
    s = _settings(auth_owner_emails="boss@x.io")
    rando = _persisted(db_session, Identity(subject="proxy|rando@x.io", email="rando@x.io",
                                            display_name="rando", source="proxy"), s)
    db_session.flush()
    assert rando.is_owner is False
    boss = _persisted(db_session, Identity(subject="proxy|boss@x.io", email="Boss@X.io",
                                           display_name="boss", source="proxy"), s)
    db_session.flush()
    assert boss.is_owner is True   # listed (canonicalized) → owner
