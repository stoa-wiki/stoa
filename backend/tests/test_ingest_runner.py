import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from stoa.config import Settings
from stoa.ingest.runner import claim_job, recover_orphaned_jobs, run_with_retry
from stoa.ingest.schemas import IngestDigest, IngestResult
from stoa.models import Base, IngestJob, Source
from stoa.repository import create_brain


@pytest.fixture()
def session_factory(pg_url):
    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    engine.dispose()


def _brain_id(session_factory) -> uuid.UUID:
    with session_factory() as s:
        b = create_brain(s, name="B"); s.commit(); return b.id


def _job(session_factory, brain_id, **kw) -> uuid.UUID:
    kw.setdefault("status", "pending")
    with session_factory() as s:
        job = IngestJob(brain_id=brain_id, kind="analyze", **kw)
        s.add(job); s.commit(); return job.id


def test_claim_job_is_compare_and_swap(session_factory):
    bid = _brain_id(session_factory)
    jid = _job(session_factory, bid)
    assert claim_job(session_factory, jid) is True     # first claim wins
    assert claim_job(session_factory, jid) is False    # already running → lost
    with session_factory() as s:
        assert s.get(IngestJob, jid).status == "running"


def test_run_with_retry_retries_recoverable_then_succeeds(session_factory):
    bid = _brain_id(session_factory)
    jid = _job(session_factory, bid, max_attempts=3, job_input={"k": "v"})
    calls = {"n": 0}

    def work(session, reporter, resume):
        calls["n"] += 1
        if calls["n"] == 1:
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": "ThrottlingException"}}, "Converse")
        # Mirror the real pipeline: persist the Source on the work session (committed by the
        # driver's session_scope) and return an IngestResult; the driver then calls
        # reporter.done in a fresh txn where the source_id FK already resolves.
        src = Source(brain_id=bid, title="t", storage_uri="s3://x")
        session.add(src)
        session.flush()
        return IngestResult(source_id=src.id, digest=IngestDigest(), committed=True)

    run_with_retry(session_factory, Settings(_env_file=None), jid, work,
                   resumable=True, _sleep=lambda s: None)
    with session_factory() as s:
        job = s.get(IngestJob, jid)
        assert job.status == "done"
        assert job.attempts == 2


def test_run_with_retry_fatal_stops_immediately(session_factory):
    bid = _brain_id(session_factory)
    jid = _job(session_factory, bid, max_attempts=3, job_input={"k": "v"})

    def work(session, reporter, resume):
        from stoa.ingest.extract import ExtractionError
        raise ExtractionError("no graph")

    run_with_retry(session_factory, Settings(_env_file=None), jid, work,
                   resumable=True, _sleep=lambda s: None)
    with session_factory() as s:
        job = s.get(IngestJob, jid)
        assert job.status == "error"
        assert job.attempts == 1
        assert "could not extract" in (job.error_detail or "").lower()


def test_run_with_retry_exhausts_then_errors(session_factory):
    bid = _brain_id(session_factory)
    jid = _job(session_factory, bid, max_attempts=2, job_input={"k": "v"})

    def work(session, reporter, resume):
        from botocore.exceptions import ClientError
        raise ClientError({"Error": {"Code": "ThrottlingException"}}, "Converse")

    run_with_retry(session_factory, Settings(_env_file=None), jid, work,
                   resumable=True, _sleep=lambda s: None)
    with session_factory() as s:
        job = s.get(IngestJob, jid)
        assert job.status == "error"
        assert job.attempts == 2   # hit the ceiling


def test_done_write_is_atomic_with_work_commit(session_factory, monkeypatch):
    """If marking the job done fails, the work's pipeline writes must roll back with it —
    no committed-but-running state for the recovery sweep to mis-recover. This fails on the
    OLD design (work commits in its own scope, done() in a separate txn) and passes now that
    _mark_done runs inside the work transaction."""
    from stoa.ingest import runner as R

    bid = _brain_id(session_factory)
    jid = _job(session_factory, bid, max_attempts=3, job_input={"k": "v"})

    marker_id = uuid.uuid4()

    def work(session, reporter, resume):
        # write a row on the work session, then return a result so the driver marks done
        session.add(Source(id=marker_id, brain_id=bid, title="t", storage_uri="s3://x"))
        session.flush()
        return IngestResult(source_id=marker_id, digest=IngestDigest(), committed=True)

    # Force the done-write to fail AFTER it would have mutated the job, while still inside the
    # work transaction. With the atomic fix the whole transaction (Source + job mutation) rolls
    # back; on the old separate-transaction design the Source would already be committed.
    real_mark_done = R._mark_done

    def boom(session, job_id, result_dict):
        real_mark_done(session, job_id, result_dict)
        raise RuntimeError("done-write blew up")

    monkeypatch.setattr(R, "_mark_done", boom)

    # max_attempts=3 and RuntimeError is not recoverable, so the driver surfaces an error
    # (via reporter.error in its own txn) rather than retrying — fine for this assertion.
    run_with_retry(session_factory, Settings(_env_file=None), jid, work,
                   resumable=True, _sleep=lambda s: None)

    with session_factory() as s:
        # the Source written in the work txn must NOT have committed (rolled back with the done-write)
        assert s.get(Source, marker_id) is None
        job = s.get(IngestJob, jid)
        # and the job is not 'done' — the work transaction never committed
        assert job.status != "done"
        assert job.source_id is None


def test_run_with_retry_success_reaches_consistent_done_end_state(session_factory):
    """End-state invariant for the happy path: after a successful run, the job is 'done' with a
    populated result + source_id, AND the Source row committed — all from the one atomic txn."""
    bid = _brain_id(session_factory)
    jid = _job(session_factory, bid, max_attempts=3, job_input={"k": "v"})
    marker_id = uuid.uuid4()

    def work(session, reporter, resume):
        session.add(Source(id=marker_id, brain_id=bid, title="t", storage_uri="s3://x"))
        session.flush()
        return IngestResult(source_id=marker_id, digest=IngestDigest(new_entities=1), committed=True)

    run_with_retry(session_factory, Settings(_env_file=None), jid, work,
                   resumable=True, _sleep=lambda s: None)
    with session_factory() as s:
        job = s.get(IngestJob, jid)
        assert job.status == "done"
        assert job.source_id == marker_id
        assert job.result["source_id"] == str(marker_id)
        assert job.result["new_entities"] == 1
        assert s.get(Source, marker_id) is not None   # work data committed alongside 'done'


def test_resume_analyze_job_marks_calm_error_when_raw_bytes_missing(session_factory):
    """The shared resume helper surfaces a calm error (not a crash) when the raw bytes are gone."""
    import uuid
    from stoa.config import Settings
    from stoa.ingest.runner import resume_analyze_job
    from stoa.providers.storage import FilesystemStorage
    from stoa.providers.document import get_converter
    from stoa.providers.llm import FakeLLM
    from stoa.models import IngestJob
    import tempfile

    bid = _brain_id(session_factory)
    job_input = {"raw_key": "brains/x/raw/y/gone.txt", "source_id": str(uuid.uuid4()),
                 "brain_id": str(bid), "filename": "gone.txt", "context_note": "",
                 "denoise": False, "mode": "review"}
    jid = _job(session_factory, bid, status="pending", job_input=job_input)

    with tempfile.TemporaryDirectory() as tmp:
        resume_analyze_job(
            session_factory=session_factory, settings=Settings(_env_file=None),
            storage=FilesystemStorage(root=tmp), converter=get_converter(Settings(_env_file=None)),
            llm=FakeLLM(responses=[""]), job_id=jid, job_input=job_input)
    with session_factory() as s:
        job = s.get(IngestJob, jid)
        assert job.status == "error"
        assert "re-upload" in (job.error_detail or "").lower()


def test_heartbeat_ticker_refreshes_during_long_work(session_factory):
    """A long-running work() gets its heartbeat refreshed by the ticker, so the sweep won't
    falsely reclaim a job stuck in one slow stage."""
    import time
    from stoa.config import Settings
    from stoa.ingest.runner import run_with_retry
    from stoa.models import IngestJob

    bid = _brain_id(session_factory)
    jid = _job(session_factory, bid, job_input={"k": "v"})
    seen = {}
    def work(session, reporter, resume):
        with session_factory() as s:
            seen["start"] = s.get(IngestJob, jid).heartbeat_at
        time.sleep(0.25)   # several ticker intervals
        with session_factory() as s:
            seen["mid"] = s.get(IngestJob, jid).heartbeat_at
        return None   # no done-write needed; we only care about the mid-run heartbeat
    settings = Settings(_env_file=None, ingest_job_heartbeat_interval=0.05)
    run_with_retry(session_factory, settings, jid, work, resumable=False, _sleep=lambda s: None)
    assert seen["start"] is not None and seen["mid"] is not None
    assert seen["mid"] > seen["start"]   # ticker advanced the heartbeat mid-work


def test_recover_sweep_reclaims_stale_running_skips_fresh(session_factory):
    bid = _brain_id(session_factory)
    stale = _job(session_factory, bid, status="running", job_input={"k": "v"},
                 heartbeat_at=datetime.now(timezone.utc) - timedelta(minutes=10))
    fresh = _job(session_factory, bid, status="running", job_input={"k": "v"},
                 heartbeat_at=datetime.now(timezone.utc))
    reclaimed = []
    recover_orphaned_jobs(session_factory, Settings(_env_file=None),
                          _reschedule=lambda jid: reclaimed.append(jid))
    assert stale in reclaimed
    assert fresh not in reclaimed


def test_resume_job_dispatches_reembed_by_kind(session_factory):
    """A reembed job orphaned by a crash must re-run via run_reembed_job (its pin flips), NOT be
    fed to resume_analyze_job — which would KeyError on the missing 'raw_key' and mark the job with
    the nonsensical 'file no longer available' error. resume_job dispatches by kind."""
    from stoa.ingest.runner import resume_job
    from stoa.repository import create_brain
    from stoa.models import Brain
    with session_factory() as s:
        brain = create_brain(s, name="b", embed_model_id="fake-embedding", embed_dim=None)
        s.flush()
        bid = brain.id
        job = IngestJob(brain_id=bid, kind="reembed", status="pending",
                        job_input={"embed_model_id": "ollama/bge-m3"}, max_attempts=3)
        s.add(job); s.flush()
        jid = job.id
        s.commit()

    # A no-op LLM double good enough for an empty brain (no rows to embed).
    class _LLM:
        def for_embedder(self, m): return self
        def for_task(self, t): return self
        def embed(self, t): return [0.0] * 8
        @property
        def embedding_model_id(self): return "x"
        @property
        def inference_model_id(self): return "x"
        def stream(self, p): yield ""

    resume_job(session_factory=session_factory, settings=Settings(_env_file=None),
               storage=None, converter=None, llm=_LLM(), job_id=jid)

    with session_factory() as s:
        b = s.get(Brain, bid)
        assert b.embed_model_id == "ollama/bge-m3"  # re-embed path ran (pin flipped)
        job = s.get(IngestJob, jid)
        assert job.status == "done"  # not errored with a file-not-available message


def test_recover_sweep_errors_legacy_job_without_input(session_factory):
    bid = _brain_id(session_factory)
    legacy = _job(session_factory, bid, status="running", job_input=None,
                  heartbeat_at=datetime.now(timezone.utc) - timedelta(minutes=10))
    recover_orphaned_jobs(session_factory, Settings(_env_file=None), _reschedule=lambda jid: None)
    with session_factory() as s:
        assert s.get(IngestJob, legacy).status == "error"


def test_user_message_classifies_conversion_failure():
    from stoa.ingest.runner import _user_message_for

    class FileConversionException(Exception):
        """Mimics markitdown._exceptions.FileConversionException by class name."""
    msg = _user_message_for(FileConversionException("PptxConverter threw ..."))
    assert "couldn't read" in msg.lower()

    msg2 = _user_message_for(UnicodeDecodeError("utf-8", b"", 0, 1, "bad"))
    assert "couldn't read" in msg2.lower()


def test_user_message_keeps_extraction_and_generic():
    from stoa.ingest.runner import _user_message_for, EXTRACTION_ERROR_DETAIL
    from stoa.ingest.extract import ExtractionError
    assert _user_message_for(ExtractionError("x")) == EXTRACTION_ERROR_DETAIL
    assert "went wrong" in _user_message_for(RuntimeError("???")).lower()
