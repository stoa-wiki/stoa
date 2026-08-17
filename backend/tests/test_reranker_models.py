import pytest
from stoa.models import Brain, InstanceSettings
from stoa.repository import create_brain

pytestmark = pytest.mark.usefixtures("db_session")


def test_brain_has_reranker_model_id_default_empty(db_session):
    b = create_brain(db_session, name="b")
    db_session.flush()
    assert b.reranker_model_id == ""


def test_create_brain_accepts_reranker_model_id(db_session):
    b = create_brain(db_session, name="b", reranker_model_id="local/ms-marco-MiniLM-L-12-v2")
    db_session.flush()
    assert b.reranker_model_id == "local/ms-marco-MiniLM-L-12-v2"


def test_instance_settings_has_model_reranker(db_session):
    row = InstanceSettings(id=1)
    db_session.add(row); db_session.flush()
    assert row.model_reranker == ""
