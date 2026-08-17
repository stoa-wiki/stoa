import pytest
from stoa.config import Settings
from stoa.providers.llm import FakeLLM
from stoa.models import Brain

pytestmark = pytest.mark.usefixtures("db_session")


def test_ingest_corpus_stamps_reranker(db_session, tmp_path):
    from stoa.eval.corpus import ingest_corpus
    (tmp_path / "a.md").write_text("# Doc\nHello world.\n")
    res = ingest_corpus(session=db_session, settings=Settings(_env_file=None, llm_provider="fake"),
                        llm=FakeLLM(responses=["x"]), corpus_dir=str(tmp_path),
                        reranker_model="local/x")
    brain = db_session.get(Brain, res.brain_id)
    assert brain.reranker_model_id == "local/x"
