from stoa.repository_auth import add_grant, remove_grant, list_grants
from stoa.models import Identity, Brain


def _seed(session):
    owner = Identity(subject="owner", email="o@x.io", is_owner=True)
    friend = Identity(subject="friend", email="f@x.io")
    session.add_all([owner, friend]); session.flush()
    brain = Brain(name="shared", owner_id=owner.id); session.add(brain); session.flush()
    return owner, friend, brain


def test_add_list_remove_grant(db_session):
    owner, friend, brain = _seed(db_session)
    add_grant(db_session, brain.id, friend.id, "write"); db_session.flush()
    rows = list_grants(db_session, brain.id)
    assert [(g.identity_id, g.role) for g in rows] == [(friend.id, "write")]
    remove_grant(db_session, brain.id, friend.id); db_session.flush()
    assert list_grants(db_session, brain.id) == []


def test_add_grant_is_idempotent_upsert(db_session):
    owner, friend, brain = _seed(db_session)
    add_grant(db_session, brain.id, friend.id, "read"); db_session.flush()
    add_grant(db_session, brain.id, friend.id, "write"); db_session.flush()  # updates role
    rows = list_grants(db_session, brain.id)
    assert len(rows) == 1 and rows[0].role == "write"


def test_grant_by_email_resolves_existing_identity(db_session):
    # An already-registered identity (keyed on a provider sub, NOT oidc|email) must receive the
    # grant on its real row — not a fabricated invite| duplicate.
    from stoa.repository_auth import get_identity_by_email
    owner = Identity(subject="auth0|owner", email="o@x.io", is_owner=True)
    friend = Identity(subject="auth0|friend123", email="friend@x.io")  # real sub, not oidc|email
    db_session.add_all([owner, friend]); db_session.flush()
    brain = Brain(name="shared", owner_id=owner.id); db_session.add(brain); db_session.flush()
    resolved = get_identity_by_email(db_session, "friend@x.io")
    assert resolved is not None and resolved.id == friend.id and resolved.subject == "auth0|friend123"
    add_grant(db_session, brain.id, friend.id, "read"); db_session.flush()
    rows = list_grants(db_session, brain.id)
    assert [(g.identity_id, g.role) for g in rows] == [(friend.id, "read")]
