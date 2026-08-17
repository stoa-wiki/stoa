import uuid
from stoa.models import Identity, BrainGrant, ApiToken, Brain


def test_identity_defaults(db_session):
    ident = Identity(subject="oidc|abc", email="a@x.io", display_name="A")
    db_session.add(ident)
    db_session.flush()
    assert isinstance(ident.id, uuid.UUID)
    assert ident.is_owner is False


def test_brain_owner_nullable_and_grant_roundtrip(db_session):
    owner = Identity(subject="s1", email="o@x.io", is_owner=True)
    db_session.add(owner); db_session.flush()
    brain = Brain(name="B", owner_id=owner.id)
    db_session.add(brain); db_session.flush()
    assert brain.owner_id == owner.id

    grantee = Identity(subject="s2", email="g@x.io")
    db_session.add(grantee); db_session.flush()
    grant = BrainGrant(brain_id=brain.id, identity_id=grantee.id, role="read")
    db_session.add(grant); db_session.flush()
    assert grant.role == "read"


def test_brain_owner_id_defaults_null(db_session):
    """Dormant seam: a brain created with no owner (auth off) has NULL owner_id."""
    brain = Brain(name="local")
    db_session.add(brain); db_session.flush()
    assert brain.owner_id is None


def test_api_token_stores_hash_not_token(db_session):
    owner = Identity(subject="s3", email="t@x.io")
    db_session.add(owner); db_session.flush()
    tok = ApiToken(identity_id=owner.id, token_hash="deadbeef", prefix="stoa_pat",
                   last4="ab12", name="cli", scope="read")
    db_session.add(tok); db_session.flush()
    assert tok.revoked_at is None and tok.scope == "read"


def test_grant_uniqueness_enforced(db_session):
    """uq_grant_brain_identity: a second grant for the same (brain, identity) must fail."""
    import pytest
    from sqlalchemy.exc import IntegrityError
    owner = Identity(subject="uq1", email="o@x.io")
    grantee = Identity(subject="uq2", email="g@x.io")
    db_session.add_all([owner, grantee]); db_session.flush()
    brain = Brain(name="B", owner_id=owner.id); db_session.add(brain); db_session.flush()
    db_session.add(BrainGrant(brain_id=brain.id, identity_id=grantee.id, role="read")); db_session.flush()
    db_session.add(BrainGrant(brain_id=brain.id, identity_id=grantee.id, role="write"))
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()
