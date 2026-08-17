"""Re-embed swaps a brain's embedder atomically: all chunks/nodes/pages re-embed under the new
model and brain.embed_model_id/embed_dim flip together; the work runs in one transaction on the
existing run_with_retry machinery. DB-backed — skips without Postgres."""
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from stoa.config import Settings
from stoa.models import Base, Brain, Chunk, IngestJob, Node, Source


@pytest.fixture()
def session_factory(pg_url):
    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    engine.dispose()


class _NewModelLLM:
    """Provider double: embeds to a NEW dimension under the target model; records the bound model."""
    def __init__(self, dim):
        self._dim = dim
        self.bound = None
    def for_embedder(self, model_id):
        self.bound = model_id
        return self
    def for_task(self, t):
        return self
    def embed(self, text):
        return [0.5] * self._dim
    @property
    def embedding_model_id(self):
        return self.bound or "x"
    @property
    def inference_model_id(self):
        return "x"
    def stream(self, p):
        yield ""


def _seed_brain(session, dim=8):
    from stoa.repository import create_brain
    brain = create_brain(session, name="b", embed_model_id="ollama/bge-m3", embed_dim=dim)
    session.flush()
    src = Source(brain_id=brain.id, title="t", storage_uri="mem://x", status="done")
    session.add(src); session.flush()
    session.add(Chunk(brain_id=brain.id, source_id=src.id, text="hello", ordinal=0,
                      embedding=[0.0] * dim))
    session.add(Node(brain_id=brain.id, name="Acme", summary="a co", embedding=[0.0] * dim))
    session.flush()
    return brain


# Target an UNCATALOGUED embedder id so embedder_dim() returns None and BrainEmbedder stamps the
# dim lazily from the first real vector. (A catalogued id like openai/text-embedding-3-small has a
# fixed 1536-dim in litellm's offline metadata, which would mismatch the _NewModelLLM(16) double and
# trip BrainEmbedder's guard — the guard correctly refuses an embedder whose output dim contradicts
# the brain's pinned dim. Using an uncatalogued id lets the test exercise the genuine swap-to-new-dim
# path; the production logic in runner.py/stages.py is unchanged from spec.)
_TARGET_MODEL = "ollama/test-embed-16"


def test_reembed_swaps_model_and_dim_atomically(session_factory):
    from stoa.ingest.runner import reembed_brain
    with session_factory() as s:
        brain = _seed_brain(s, dim=8)
        bid = brain.id
        s.commit()

    # Re-embed to a 16-dim model in one transaction
    with session_factory() as s:
        n = reembed_brain(session=s, settings=Settings(_env_file=None),
                          llm=_NewModelLLM(16), brain_id=bid,
                          target_model_id=_TARGET_MODEL)
        s.commit()
        assert n >= 2  # at least the chunk + node

    with session_factory() as s:
        b = s.get(Brain, bid)
        assert b.embed_model_id == _TARGET_MODEL
        assert b.embed_dim == 16
        chunk = s.query(Chunk).filter(Chunk.brain_id == bid).first()
        assert len(chunk.embedding) == 16


def test_run_reembed_job_marks_done(session_factory):
    from stoa.ingest.runner import run_reembed_job
    from stoa.api.routes.ingest import _create_job
    with session_factory() as s:
        brain = _seed_brain(s, dim=8)
        bid = brain.id
        s.commit()
    job_id = _create_job(session_factory, brain_id=bid, kind="reembed",
                         job_input={"embed_model_id": _TARGET_MODEL})
    run_reembed_job(session_factory=session_factory, settings=Settings(_env_file=None),
                    llm=_NewModelLLM(16), job_id=job_id, brain_id=bid,
                    target_model_id=_TARGET_MODEL)
    with session_factory() as s:
        job = s.get(IngestJob, job_id)
        assert job.status == "done"
        assert job.result and job.result.get("reembedded", 0) >= 2
