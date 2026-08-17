import pytest
from stoa.api.schemas import SettingsUpdate
from stoa.config import Settings
from stoa.settings_store import effective_settings, upsert_settings, effective_view

pytestmark = pytest.mark.usefixtures("db_session")


def test_settings_update_accepts_model_reranker():
    assert SettingsUpdate(model_reranker="local/x").model_reranker == "local/x"


def test_model_reranker_round_trips_through_store(db_session):
    upsert_settings(db_session, {"model_reranker": "bedrock/cohere.rerank-v3-5:0"})
    db_session.flush()
    eff = effective_settings(Settings(_env_file=None), db_session)
    assert eff.model_reranker == "bedrock/cohere.rerank-v3-5:0"
    assert effective_view(Settings(_env_file=None), db_session)["model_reranker"] == "bedrock/cohere.rerank-v3-5:0"
