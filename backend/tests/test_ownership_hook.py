"""The ownership-decision hook is injectable.

The single-owner OSS rule ("first eligible login on a fresh instance becomes THE instance owner")
must be pluggable so a downstream layer can inject its own policy (e.g. auto-provision a per-signup
tenant owner) WITHOUT forking bootstrap. The default (no hook) MUST remain byte-identical to today:
`owner_eligible and count_owners(session) == 0`.
"""
from stoa.auth.bootstrap import claim_or_load_identity
from stoa.auth.identity import Identity


def test_default_single_owner_bootstrap_unchanged(db_session):
    # Fresh instance (0 owners): the first eligible login becomes THE owner (today's behavior).
    first = claim_or_load_identity(
        db_session, Identity(subject="oidc|a", email="a@x.io", source="oidc"),
        owner_eligible=True)
    db_session.flush()
    assert first.is_owner is True
    # A second eligible login: count_owners() is now 1 -> the default decision returns False.
    second = claim_or_load_identity(
        db_session, Identity(subject="oidc|b", email="b@x.io", source="oidc"),
        owner_eligible=True)
    db_session.flush()
    assert second.is_owner is False


def test_decide_owner_hook_overridable(db_session):
    # Fresh instance, owner_eligible=True -- but the injected hook vetoes ownership. The identity is
    # created as a NORMAL user, proving the hook overrides the count_owners()==0 rule.
    row = claim_or_load_identity(
        db_session, Identity(subject="oidc|a", email="a@x.io", source="oidc"),
        owner_eligible=True, decide_owner=lambda s, ident: False)
    db_session.flush()
    assert row.is_owner is False


def test_decide_owner_hook_can_grant(db_session):
    # A single call on a fresh instance with a hook that grants ownership -> is_owner True. This
    # proves the hook is actually consulted (not bypassed). One row only, so the single-owner index
    # is not violated.
    row = claim_or_load_identity(
        db_session, Identity(subject="oidc|a", email="a@x.io", source="oidc"),
        owner_eligible=True, decide_owner=lambda s, ident: True)
    db_session.flush()
    assert row.is_owner is True


def test_decide_owner_hook_still_gated_by_owner_eligible(db_session):
    # The hook is AND-ed with owner_eligible: an ineligible caller is never crowned even if the hook
    # would grant. Preserves the fail-closed eligibility gate.
    row = claim_or_load_identity(
        db_session, Identity(subject="oidc|a", email="a@x.io", source="oidc"),
        owner_eligible=False, decide_owner=lambda s, ident: True)
    db_session.flush()
    assert row.is_owner is False
