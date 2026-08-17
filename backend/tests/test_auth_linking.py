"""Account-linking security core.

The two SECURITY tests here are the account-takeover guards: an UNVERIFIED email must NOT link into
an existing identity, and must NOT merge a pending invite's shared-brain grants. They assert a
DIFFERENT identity / a grant NOT transferred — a weaker assertion would let the guard silently rot.
"""
from __future__ import annotations


def test_link_by_verified_email_reuses_identity(db_session):
    from stoa.auth.linking import resolve_or_link
    a = resolve_or_link(db_session, provider="google", subject="g|1", email="sam@x.io",
                        email_verified=True, display_name="Sam"); db_session.flush()
    b = resolve_or_link(db_session, provider="okta", subject="o|9", email="sam@x.io",
                        email_verified=True, display_name="Sam"); db_session.flush()
    assert a.id == b.id  # linked


def test_unverified_email_does_not_link(db_session):
    from stoa.auth.linking import resolve_or_link
    a = resolve_or_link(db_session, provider="google", subject="g|1", email="sam@x.io",
                        email_verified=True, display_name="Sam"); db_session.flush()
    b = resolve_or_link(db_session, provider="evil", subject="e|1", email="sam@x.io",
                        email_verified=False, display_name="Not Sam"); db_session.flush()
    assert b.id != a.id  # NOT linked — takeover prevented; a separate identity


def test_same_provider_subject_returns_same_identity(db_session):
    from stoa.auth.linking import resolve_or_link
    a = resolve_or_link(db_session, provider="google", subject="g|1", email="sam@x.io",
                        email_verified=True, display_name="Sam"); db_session.flush()
    a2 = resolve_or_link(db_session, provider="google", subject="g|1", email="sam@x.io",
                         email_verified=True, display_name="Sam"); db_session.flush()
    assert a.id == a2.id  # idempotent; no duplicate IdentityLogin (unique constraint honored)


def test_no_duplicate_login_row_on_repeat(db_session):
    # Idempotency at the storage layer: repeated logins by the same (provider, subject) must not
    # accumulate IdentityLogin rows (the unique constraint + savepoint-guarded insert hold).
    from stoa.models import IdentityLogin
    from stoa.auth.linking import resolve_or_link
    resolve_or_link(db_session, provider="google", subject="g|1", email="sam@x.io",
                    email_verified=True, display_name="Sam"); db_session.flush()
    resolve_or_link(db_session, provider="google", subject="g|1", email="sam@x.io",
                    email_verified=True, display_name="Sam"); db_session.flush()
    logins = db_session.query(IdentityLogin).filter_by(provider="google", subject="g|1").all()
    assert len(logins) == 1


def test_invite_merge_transfers_grants_on_verified_email(db_session):
    from stoa.models import Identity as IdentityRow, Brain, BrainGrant
    from stoa.auth.linking import resolve_or_link
    invite = IdentityRow(subject="invite|sam@x.io", email="sam@x.io"); db_session.add(invite); db_session.flush()
    brain = Brain(name="shared"); db_session.add(brain); db_session.flush()
    db_session.add(BrainGrant(brain_id=brain.id, identity_id=invite.id, role="read")); db_session.flush()
    real = resolve_or_link(db_session, provider="google", subject="g|sam", email="sam@x.io",
                           email_verified=True, display_name="Sam"); db_session.flush()
    grants = db_session.query(BrainGrant).filter_by(brain_id=brain.id).all()
    assert len(grants) == 1 and grants[0].identity_id == real.id  # grant transferred, invite merged


def test_invite_not_merged_on_unverified_email(db_session):
    # An unverified email must NOT merge (or link into) a pending invite → no grant transfer.
    from stoa.models import Identity as IdentityRow, Brain, BrainGrant
    from stoa.auth.linking import resolve_or_link
    invite = IdentityRow(subject="invite|sam@x.io", email="sam@x.io"); db_session.add(invite); db_session.flush()
    brain = Brain(name="shared"); db_session.add(brain); db_session.flush()
    db_session.add(BrainGrant(brain_id=brain.id, identity_id=invite.id, role="read")); db_session.flush()
    real = resolve_or_link(db_session, provider="evil", subject="e|sam", email="sam@x.io",
                           email_verified=False, display_name="x"); db_session.flush()
    # invite grant stays with the invite identity, NOT transferred to the unverified login
    grants = db_session.query(BrainGrant).filter_by(brain_id=brain.id).all()
    assert len(grants) == 1 and grants[0].identity_id == invite.id


def test_invite_row_deleted_after_merge(db_session):
    # The spent invite placeholder is removed so it can't shadow the real identity or be re-granted.
    from stoa.models import Identity as IdentityRow, Brain, BrainGrant
    from stoa.auth.linking import resolve_or_link
    invite = IdentityRow(subject="invite|sam@x.io", email="sam@x.io"); db_session.add(invite); db_session.flush()
    brain = Brain(name="shared"); db_session.add(brain); db_session.flush()
    db_session.add(BrainGrant(brain_id=brain.id, identity_id=invite.id, role="read")); db_session.flush()
    resolve_or_link(db_session, provider="google", subject="g|sam", email="sam@x.io",
                    email_verified=True, display_name="Sam"); db_session.flush()
    assert db_session.query(IdentityRow).filter_by(subject="invite|sam@x.io").first() is None


def test_invite_merge_keeps_stronger_role_on_overlap(db_session):
    # If the real identity ALREADY has a (weaker) grant on a brain the invite also granted (write),
    # the merge must keep the STRONGER role and not crash on the uq_grant_brain_identity collision.
    # Seed the real identity + its login + a weak read grant directly (no resolve_or_link, so the
    # merge doesn't pre-fire during setup), then log in cross-provider via a verified email match.
    from stoa.models import Identity as IdentityRow, IdentityLogin, Brain, BrainGrant
    from stoa.auth.linking import resolve_or_link
    real = IdentityRow(subject="google|g|sam", email="sam@x.io", display_name="Sam")
    db_session.add(real); db_session.flush()
    db_session.add(IdentityLogin(identity_id=real.id, provider="google", subject="g|sam",
                                 email="sam@x.io"))
    brain = Brain(name="shared"); db_session.add(brain); db_session.flush()
    db_session.add(BrainGrant(brain_id=brain.id, identity_id=real.id, role="read"))
    # A pending invite for the same email holds a STRONGER write grant on the same brain.
    invite = IdentityRow(subject="invite|sam@x.io", email="sam@x.io"); db_session.add(invite); db_session.flush()
    db_session.add(BrainGrant(brain_id=brain.id, identity_id=invite.id, role="write")); db_session.flush()
    # Cross-provider verified login → step 2 links to `real` by email → merge fires with an overlap.
    real2 = resolve_or_link(db_session, provider="okta", subject="o|sam", email="sam@x.io",
                            email_verified=True, display_name="Sam"); db_session.flush()
    assert real2.id == real.id  # linked to the existing identity by verified email
    grants = db_session.query(BrainGrant).filter_by(brain_id=brain.id).all()
    assert len(grants) == 1 and grants[0].identity_id == real.id and grants[0].role == "write"


def test_legacy_raw_subject_identity_is_adopted_for_default_provider(db_session):
    # A user provisioned by the pre-multi-provider callback has an identity keyed on the RAW `sub`
    # (no IdentityLogin row). A subsequent login via the default provider (stoa_idp) must adopt that
    # SAME identity (not orphan them into a new composite-subject row) and backfill a login row.
    from stoa.models import Identity as IdentityRow, IdentityLogin
    from stoa.auth.linking import resolve_or_link
    legacy = IdentityRow(subject="cognito-sub-123", email="leg@x.io", display_name="Leg", is_owner=True)
    db_session.add(legacy); db_session.flush()
    got = resolve_or_link(db_session, provider="stoa_idp", subject="cognito-sub-123",
                          email="leg@x.io", email_verified=True, display_name="Leg"); db_session.flush()
    assert got.id == legacy.id  # adopted, not orphaned
    assert db_session.query(IdentityLogin).filter_by(
        provider="stoa_idp", subject="cognito-sub-123").count() == 1  # login backfilled


def test_step1_verified_relogin_merges_pending_invite(db_session):
    # unverified-first (email="") then verified-relogin SAME provider+subject must merge the invite.
    # Regression lock: the step-1 exact-match branch used to return BEFORE _merge_invite, stranding
    # the invited grant forever (silent sharing failure, never self-healing).
    from stoa.models import Identity as IdentityRow, Brain, BrainGrant
    from stoa.auth.linking import resolve_or_link
    invite = IdentityRow(subject="invite|sam@x.io", email="sam@x.io"); db_session.add(invite); db_session.flush()
    brain = Brain(name="shared"); db_session.add(brain); db_session.flush()
    db_session.add(BrainGrant(brain_id=brain.id, identity_id=invite.id, role="read")); db_session.flush()
    # 1st login: unverified → identity with email="" , invite NOT merged yet
    r1 = resolve_or_link(db_session, provider="google", subject="g|sam", email="sam@x.io", email_verified=False, display_name="Sam"); db_session.flush()
    assert db_session.query(BrainGrant).filter_by(brain_id=brain.id).one().identity_id == invite.id  # still with invite
    # 2nd login: SAME provider+subject, now VERIFIED → step 1 upgrade + merge
    r2 = resolve_or_link(db_session, provider="google", subject="g|sam", email="sam@x.io", email_verified=True, display_name="Sam"); db_session.flush()
    assert r2.id == r1.id                      # same person, same identity
    assert db_session.get(IdentityRow, r2.id).email == "sam@x.io"   # email upgraded
    grants = db_session.query(BrainGrant).filter_by(brain_id=brain.id).all()
    assert len(grants) == 1 and grants[0].identity_id == r2.id      # invite MERGED on the verified relogin


def test_step1_unverified_relogin_does_not_merge(db_session):
    # relogin still unverified must NOT merge (email stays "", invite untouched).
    from stoa.models import Identity as IdentityRow, Brain, BrainGrant
    from stoa.auth.linking import resolve_or_link
    invite = IdentityRow(subject="invite|sam@x.io", email="sam@x.io"); db_session.add(invite); db_session.flush()
    brain = Brain(name="shared"); db_session.add(brain); db_session.flush()
    db_session.add(BrainGrant(brain_id=brain.id, identity_id=invite.id, role="read")); db_session.flush()
    r1 = resolve_or_link(db_session, provider="google", subject="g|sam", email="sam@x.io", email_verified=False, display_name="Sam"); db_session.flush()
    r2 = resolve_or_link(db_session, provider="google", subject="g|sam", email="sam@x.io", email_verified=False, display_name="Sam"); db_session.flush()
    assert r2.id == r1.id and db_session.get(IdentityRow, r2.id).email == ""
    assert db_session.query(BrainGrant).filter_by(brain_id=brain.id).one().identity_id == invite.id  # NOT merged


def test_pre_hijack_unverified_preseed_does_not_capture_later_verified_login(db_session):
    # Account PRE-HIJACKING (Sudhodanan & Paverd 2022) — the reverse of the one-directional guard.
    # An attacker who logs in FIRST with an UNVERIFIED victim email must NOT capture the victim's
    # later VERIFIED login via a different provider. Root-cause fix: an unverified email never
    # becomes a persisted linking key (identities.email), so step 2's email match can't hit it.
    from stoa.auth.linking import resolve_or_link
    # 1. Attacker logs in FIRST, unverified, with the victim's email.
    atk = resolve_or_link(db_session, provider="cognito", subject="atk|1",
                          email="victim@corp.io", email_verified=False, display_name="atk"); db_session.flush()
    # 2. Victim later logs in via a DIFFERENT provider, same email, VERIFIED.
    vic = resolve_or_link(db_session, provider="google", subject="g|victim",
                          email="victim@corp.io", email_verified=True, display_name="Victim"); db_session.flush()
    # The victim MUST NOT land on the attacker's identity.
    assert vic.id != atk.id, "pre-hijack: verified victim captured by attacker's unverified pre-seed"
    # And the attacker's identity must not carry the victim's email as a linking key.
    from stoa.models import Identity as IdentityRow
    assert db_session.get(IdentityRow, atk.id).email == ""


def test_unverified_new_login_creates_isolated_identity(db_session):
    # An unverified login with no prior (provider,subject) and no email match creates its OWN
    # identity — it never links to anything, but it DOES get persisted (no crash / no None).
    from stoa.auth.linking import resolve_or_link
    row = resolve_or_link(db_session, provider="google", subject="g|new", email="new@x.io",
                          email_verified=False, display_name="New"); db_session.flush()
    assert row is not None and row.subject == "google|g|new"


# --- L8: email canonicalization (lowercase/trim) so a mixed-case invite doesn't strand --------------
#
# Email is case-insensitive at every real IdP (the domain always, the local-part in practice), so an
# invite to "Victim@Corp.io" and a later verified login asserting "victim@corp.io" are the SAME human.
# Both the invite WRITE (post_grant) and the login EXTRACTION (identity_from_userinfo) canonicalize to
# a stable key so the exact-string match in resolve_or_link / _merge_invite lines up. Linking stays
# gated on email_verified — canonicalization must NOT weaken the account-takeover guard.


def test_identity_from_userinfo_canonicalizes_email(db_session):
    # L8 (extraction): the email KEY is lowercased + trimmed; display_name is untouched.
    from stoa.auth.oidc import identity_from_userinfo
    subject, email, name, verified = identity_from_userinfo(
        {"sub": "x", "email": "  Victim@Corp.io ", "name": "Victim", "email_verified": True})
    assert email == "victim@corp.io" and verified is True and name == "Victim"


def test_invite_merged_when_verified_login_email_case_differs(db_session):
    # L8 (the heal): an invite stored under the CANONICAL email key is merged when a VERIFIED login's
    # IdP asserts a DIFFERENTLY-cased email. identity_from_userinfo canonicalizes the login email so it
    # agrees with the stored key; without that the invited grant strands forever (today the mixed-case
    # login email misses the invite lookup → NOT merged → this fails first).
    from stoa.models import Identity as IdentityRow, Brain, BrainGrant
    from stoa.auth.linking import resolve_or_link
    from stoa.auth.oidc import identity_from_userinfo
    invite = IdentityRow(subject="invite|victim@corp.io", email="victim@corp.io")
    db_session.add(invite); db_session.flush()
    brain = Brain(name="shared"); db_session.add(brain); db_session.flush()
    db_session.add(BrainGrant(brain_id=brain.id, identity_id=invite.id, role="read")); db_session.flush()
    # The IdP asserts the email with DIFFERENT casing on the verified login.
    subject, email, name, verified = identity_from_userinfo(
        {"sub": "g|victim", "email": "Victim@Corp.io", "name": "Victim", "email_verified": True})
    real = resolve_or_link(db_session, provider="google", subject=subject, email=email,
                           email_verified=verified, display_name=name); db_session.flush()
    grants = db_session.query(BrainGrant).filter_by(brain_id=brain.id).all()
    assert len(grants) == 1 and grants[0].identity_id == real.id  # merged onto the real identity, not stranded


def test_invite_not_merged_on_unverified_login_regardless_of_case(db_session):
    # L8 (guard unchanged): an UNVERIFIED login must STILL NOT merge the invite — canonicalization
    # must not weaken the account-takeover guard. Even with a case-matching email, the unverified
    # login gets its own isolated identity and the grant stays with the invite.
    from stoa.models import Identity as IdentityRow, Brain, BrainGrant
    from stoa.auth.linking import resolve_or_link
    from stoa.auth.oidc import identity_from_userinfo
    invite = IdentityRow(subject="invite|victim@corp.io", email="victim@corp.io")
    db_session.add(invite); db_session.flush()
    brain = Brain(name="shared"); db_session.add(brain); db_session.flush()
    db_session.add(BrainGrant(brain_id=brain.id, identity_id=invite.id, role="read")); db_session.flush()
    subject, email, name, verified = identity_from_userinfo(
        {"sub": "e|1", "email": "Victim@Corp.io", "email_verified": False})
    real = resolve_or_link(db_session, provider="evil", subject=subject, email=email,
                           email_verified=verified, display_name="x"); db_session.flush()
    assert real.id != invite.id  # unverified never links into the invite
    grants = db_session.query(BrainGrant).filter_by(brain_id=brain.id).all()
    assert len(grants) == 1 and grants[0].identity_id == invite.id  # grant stays with the invite


def test_post_grant_stores_invite_email_canonically(client_db, monkeypatch):
    # L8 (write): post_grant canonicalizes body.email before creating the invite, so an invite to a
    # MIXED-case address is stored under the canonical `invite|<lowercased>` subject. Today it stores
    # the raw-case subject → this fails first.
    from stoa.api import deps
    from stoa.auth.session import COOKIE_NAME
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.repository_auth import get_identity_by_subject
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|owner", email="owner@x.io", is_owner=True); s.add(me); s.commit()
    brain = Brain(name="mine", owner_id=me.id); s.add(brain); s.commit()
    bid = str(brain.id); s.close()
    store = client_db._stoa_app.state.session_store
    sid = store.create(subject="oidc|owner", email="owner@x.io", display_name="owner")
    client_db._c.cookies.set(COOKIE_NAME, sid)
    try:
        tok = store.csrf_for(sid)
        r = client_db.post(f"/auth/brains/{bid}/grants",
                           json={"email": "  Victim@Corp.io ", "role": "read"},
                           headers={"Origin": "http://testserver", "X-CSRF-Token": tok})
        assert r.status_code == 200, r.text
        s2 = client_db._stoa_session_factory()
        assert get_identity_by_subject(s2, "invite|victim@corp.io") is not None  # canonical key stored
        assert get_identity_by_subject(s2, "invite|  Victim@Corp.io ") is None   # raw-case NOT stored
        s2.close()
    finally:
        client_db._c.cookies.clear()
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
