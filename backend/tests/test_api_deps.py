from stoa.api.deps import get_settings_dep, get_llm_dep
from stoa.config import Settings
from stoa.providers.llm import FakeLLM, LLMProvider


def test_settings_dep_returns_settings():
    assert isinstance(get_settings_dep(), Settings)


def test_llm_dep_returns_provider(db_session):
    # default config => fake provider
    llm = get_llm_dep(get_settings_dep(), session=db_session)
    assert isinstance(llm, LLMProvider)


def test_get_llm_dep_uses_db_settings_over_env(db_session):
    # DB says openai+key; env says fake. get_llm_dep should build for the DB provider.
    from stoa.settings_store import upsert_settings
    from stoa.config import Settings
    from stoa.api import deps
    from stoa.providers.llm import LiteLLMProvider

    upsert_settings(db_session, {"llm_provider": "openai", "openai_api_key": "sk-x",
                                 "model_embed": "openai/text-embedding-3-small"})
    db_session.flush()
    llm = deps.get_llm_dep(settings=Settings(_env_file=None, llm_provider="fake"), session=db_session)
    assert isinstance(llm, LiteLLMProvider)
    assert llm.embedding_model_id == "openai/text-embedding-3-small"
