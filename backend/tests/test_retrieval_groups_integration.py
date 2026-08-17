"""retrieve() groups by embedder: same-embedder brains → one group, no note; mixed → a note, and
no crash. DB-backed (skips without Postgres)."""
import uuid

from stoa.config import Settings
from stoa.providers.llm import FakeLLM
from stoa.repository import create_brain
from stoa.retrieval.pipeline import retrieve


def test_uniform_embedder_no_note(db_session):
    b1 = create_brain(db_session, name="A", embed_model_id="fake-embedding", embed_dim=None)
    b2 = create_brain(db_session, name="B", embed_model_id="fake-embedding", embed_dim=None)
    db_session.flush()
    r = retrieve(session=db_session, settings=Settings(_env_file=None), llm=FakeLLM(responses=[""]),
                 brain_ids=[b1.id, b2.id], question="hello")
    assert r.embedder_note == ""


def test_mixed_embedder_sets_note(db_session):
    b1 = create_brain(db_session, name="Notes", embed_model_id="fake-embedding", embed_dim=None)
    b2 = create_brain(db_session, name="Work", embed_model_id="other/model", embed_dim=None)
    db_session.flush()
    r = retrieve(session=db_session, settings=Settings(_env_file=None), llm=FakeLLM(responses=[""]),
                 brain_ids=[b1.id, b2.id], question="hello")
    assert r.embedder_note  # non-empty
    assert "Work" in r.embedder_note and "re-embed" in r.embedder_note.lower()
