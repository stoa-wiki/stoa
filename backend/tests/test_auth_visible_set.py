import uuid
from stoa.models import Identity, Brain, BrainGrant
from stoa.repository_auth import visible_brain_ids


def _ident(session, sub, owner=False):
    i = Identity(subject=sub, email=f"{sub}@x.io", is_owner=owner)
    session.add(i); session.flush(); return i


def test_owner_sees_only_own_and_granted(db_session):
    a = _ident(db_session, "a"); b = _ident(db_session, "b")
    ba = Brain(name="a-brain", owner_id=a.id)
    bb = Brain(name="b-brain", owner_id=b.id)
    db_session.add_all([ba, bb]); db_session.flush()
    # a sees only a-brain
    assert visible_brain_ids(db_session, a.id) == {ba.id}
    # grant a read on b-brain → now a sees both
    db_session.add(BrainGrant(brain_id=bb.id, identity_id=a.id, role="read")); db_session.flush()
    assert visible_brain_ids(db_session, a.id) == {ba.id, bb.id}


def test_none_owner_id_means_no_scoping_signal(db_session):
    # owner_id=None (implicit-owner / legacy) is visible to the implicit owner via the None sentinel.
    b = Brain(name="local")  # owner_id NULL
    db_session.add(b); db_session.flush()
    assert visible_brain_ids(db_session, None) == {b.id}
