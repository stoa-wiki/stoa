from stoa.repository import create_brain, list_brains, get_brain, create_source


def test_create_and_list_brain(db_session):
    b = create_brain(db_session, name="Research", description="papers")
    db_session.flush()
    assert get_brain(db_session, b.id).name == "Research"
    assert any(x.id == b.id for x in list_brains(db_session))


def test_create_source(db_session):
    b = create_brain(db_session, name="B")
    db_session.flush()
    s = create_source(db_session, brain_id=b.id, title="doc.txt",
                      context_note="a note", storage_uri="s3://x/y", content_type="text/plain")
    db_session.flush()
    assert s.brain_id == b.id and s.status == "pending"
