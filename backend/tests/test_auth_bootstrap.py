from stoa.auth.bootstrap import claim_or_load_identity
from stoa.auth.identity import Identity
from stoa.models import Identity as IdentityRow


def test_first_verified_person_becomes_owner(db_session):
    ident = Identity(subject="oidc|first", email="first@x.io", source="oidc")
    row = claim_or_load_identity(db_session, ident)
    db_session.flush()
    assert row.is_owner is True


def test_second_person_is_not_owner_and_must_be_invited(db_session):
    claim_or_load_identity(db_session, Identity(subject="oidc|a", email="a@x.io", source="oidc"))
    db_session.flush()
    row = claim_or_load_identity(db_session, Identity(subject="oidc|b", email="b@x.io", source="oidc"))
    db_session.flush()
    assert row.is_owner is False


def test_returning_owner_is_loaded_not_duplicated(db_session):
    claim_or_load_identity(db_session, Identity(subject="oidc|a", email="a@x.io", source="oidc"))
    db_session.flush()
    claim_or_load_identity(db_session, Identity(subject="oidc|a", email="a@x.io", source="oidc"))
    db_session.flush()
    assert db_session.query(IdentityRow).count() == 1


def test_two_owners_rejected_at_db_level(db_session):
    import pytest
    from sqlalchemy.exc import IntegrityError
    from stoa.models import Identity as IdentityRow
    db_session.add(IdentityRow(subject="s1", email="a@x.io", is_owner=True)); db_session.flush()
    db_session.add(IdentityRow(subject="s2", email="b@x.io", is_owner=True))
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_owner_collision_falls_back_to_non_owner(db_session, monkeypatch):
    # An owner already exists in the DB...
    db_session.add(IdentityRow(subject="winner", email="w@x.io", is_owner=True)); db_session.flush()
    # ...but a racing first-login mis-reads the owner count as 0 (simulating the TOCTOU window), so
    # it attempts is_owner=True and collides on the single-owner index. (Keys on count_owners since
    # the owner decision does — owner-bootstrap hardening.)
    import stoa.auth.bootstrap as B
    monkeypatch.setattr(B, "count_owners", lambda s: 0)
    row = claim_or_load_identity(db_session, Identity(subject="loser", email="l@x.io", source="oidc"))
    db_session.flush()
    assert row is not None            # regression: previously returned None
    assert row.subject == "loser"
    assert row.is_owner is False      # demoted to non-owner; the winner keeps ownership
