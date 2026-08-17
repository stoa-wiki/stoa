"""The load-bearing requirement: a DbProgressReporter's writes must be visible to a
SEPARATE session mid-run (committed in their own short transaction), so the polling
endpoint can observe progress while the pipeline's long transaction is still open."""
import uuid

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from stoa.ingest.progress import DbProgressReporter
from stoa.ingest.stages import Stage
from stoa.models import Base, Brain, IngestJob, Source


def _factory(pg_url):
    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine, class_=Session, expire_on_commit=False)


def test_progress_visible_across_sessions(pg_url):
    engine, factory = _factory(pg_url)
    try:
        # seed a brain + a pending job
        with factory() as setup:
            brain = Brain(name="B")
            setup.add(brain)
            setup.flush()
            source = Source(brain_id=brain.id, title="doc", storage_uri="mem://x")
            setup.add(source)
            setup.flush()
            job = IngestJob(brain_id=brain.id, kind="analyze", status="pending")
            setup.add(job)
            setup.flush()
            job_id = job.id
            source_id = source.id
            setup.commit()

        reporter = DbProgressReporter(factory, job_id)

        reporter.stage(Stage.EXTRACT)
        # a DIFFERENT session must see the committed progress
        with factory() as poll:
            seen = poll.get(IngestJob, job_id)
            assert seen.status == "running"
            assert seen.stage == Stage.EXTRACT
            assert seen.step_i == 0 and seen.step_n == 0

        reporter.step(3, 12, "checking claim 3/12")
        with factory() as poll:
            seen = poll.get(IngestJob, job_id)
            assert seen.stage == Stage.EXTRACT  # step() does not change the stage
            assert seen.step_i == 3 and seen.step_n == 12
            assert seen.detail == "checking claim 3/12"

        reporter.error("boom")
        with factory() as poll:
            seen = poll.get(IngestJob, job_id)
            assert seen.status == "error"
            assert seen.error_detail == "boom"
    finally:
        engine.dispose()


def test_reporter_on_missing_job_is_noop(pg_url):
    engine, factory = _factory(pg_url)
    try:
        reporter = DbProgressReporter(factory, uuid.uuid4())  # job does not exist
        reporter.stage(Stage.CONVERT)  # must not raise
        reporter.step(1, 2, "x")       # must not raise
        reporter.error("boom")         # must not raise
    finally:
        engine.dispose()
