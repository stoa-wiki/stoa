from stoa.repository import create_brain, upsert_page
from stoa.models import Page


def test_upsert_inserts_then_updates(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()

    p1 = upsert_page(db_session, b.id, path="entities/alice.md", kind="entity",
                     body="# Alice\n\nv1", embedding=[0.1] * 1024)
    db_session.flush()
    assert db_session.query(Page).filter_by(brain_id=b.id).count() == 1

    # same path -> UPDATE in place, not a second row
    p2 = upsert_page(db_session, b.id, path="entities/alice.md", kind="entity",
                     body="# Alice\n\nv2 updated", embedding=[0.2] * 1024)
    db_session.flush()
    assert db_session.query(Page).filter_by(brain_id=b.id).count() == 1
    assert p1.id == p2.id
    assert db_session.get(Page, p1.id).body == "# Alice\n\nv2 updated"
