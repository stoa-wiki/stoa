import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from stoa.models import Base, Brain, IngestJob
from stoa.ingest.progress import DbProgressReporter, NullReporter


@pytest.fixture()
def session_factory(pg_url):
    """A sessionmaker against a fresh schema on the test Postgres (mirrors conftest's db_session
    setup, but yields a factory because DbProgressReporter opens its own sessions)."""
    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    engine.dispose()


def _seed_job(session_factory) -> uuid.UUID:
    """Seed a Brain (required by the ingest_jobs.brain_id FK) + a running IngestJob; return its id."""
    with session_factory() as s:
        brain = Brain(name="B")
        s.add(brain)
        s.flush()
        job = IngestJob(brain_id=brain.id, kind="analyze", status="running")
        s.add(job)
        s.commit()
        return job.id


def test_null_reporter_checkpoint_and_heartbeat_are_noops():
    r = NullReporter()
    r.checkpoint("convert", "some/key")   # must not raise
    r.checkpoint("chunk")                 # output_key optional
    r.heartbeat()                         # must not raise


def test_db_reporter_checkpoint_appends_completed_and_merges_outputs(session_factory):
    job_id = _seed_job(session_factory)

    r = DbProgressReporter(session_factory, job_id)
    r.checkpoint("convert", "k/convert")
    r.checkpoint("extract", "k/extract")

    with session_factory() as s:
        job = s.get(IngestJob, job_id)
        assert set(job.checkpoint["completed"]) == {"convert", "extract"}
        assert job.checkpoint["outputs"] == {"convert": "k/convert", "extract": "k/extract"}


def test_db_reporter_checkpoint_without_key_records_completed_only(session_factory):
    job_id = _seed_job(session_factory)
    r = DbProgressReporter(session_factory, job_id)
    r.checkpoint("store_raw")   # no output_key
    with session_factory() as s:
        job = s.get(IngestJob, job_id)
        assert job.checkpoint["completed"] == ["store_raw"]
        assert job.checkpoint["outputs"] == {}


def test_db_reporter_checkpoint_is_idempotent_for_same_stage(session_factory):
    job_id = _seed_job(session_factory)
    r = DbProgressReporter(session_factory, job_id)
    r.checkpoint("extract", "k1")
    r.checkpoint("extract", "k2")   # same stage again → no duplicate in completed; output updates
    with session_factory() as s:
        job = s.get(IngestJob, job_id)
        assert job.checkpoint["completed"] == ["extract"]   # not duplicated
        assert job.checkpoint["outputs"]["extract"] == "k2"


def test_db_reporter_heartbeat_sets_timestamp(session_factory):
    job_id = _seed_job(session_factory)
    DbProgressReporter(session_factory, job_id).heartbeat()
    with session_factory() as s:
        assert s.get(IngestJob, job_id).heartbeat_at is not None


def test_db_reporter_stage_refreshes_heartbeat(session_factory):
    """A stage transition is also a liveness ping: "making progress" == "alive", so a
    long-running job is not falsely reclaimed by the recovery sweep mid-run."""
    job_id = _seed_job(session_factory)
    DbProgressReporter(session_factory, job_id).stage("convert", "converting")
    with session_factory() as s:
        assert s.get(IngestJob, job_id).heartbeat_at is not None
