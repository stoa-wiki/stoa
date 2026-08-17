import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from stoa.config import Settings
from stoa.models import Base, Brain, IngestJob
from stoa.repository import create_brain


@pytest.fixture(autouse=True)
def _reset_jobkinds():
    """Snapshot + restore the module-level registry AND fairness hook around every test, so a test
    that registers a custom kind or installs a hook can never leak into the rest of the suite.
    Importing runner first guarantees the built-in kinds are registered before we snapshot."""
    import stoa.ingest.runner  # noqa: F401 — triggers built-in kind registration
    from stoa.ingest import jobkinds
    saved_handlers = dict(jobkinds._HANDLERS)
    saved_hook = jobkinds._fairness_hook
    try:
        yield
    finally:
        jobkinds._HANDLERS.clear()
        jobkinds._HANDLERS.update(saved_handlers)
        jobkinds.set_fairness_hook(saved_hook)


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
    kw.setdefault("kind", "analyze")
    with session_factory() as s:
        job = IngestJob(brain_id=brain_id, **kw)
        s.add(job); s.commit(); return job.id


# --- Part A: kind registry ------------------------------------------------------------------

def test_registered_kinds_lists_builtins():
    from stoa.ingest import jobkinds
    # The built-in kinds resume_job dispatches (the two with a job_input): analyze + reembed.
    assert jobkinds.registered_kinds() == ["analyze", "reembed"]


def test_dispatch_custom_kind_calls_handler_with_kwargs():
    """An external layer registers a NEW kind and resume_job dispatches to it, unchanged —
    the whole point of the seam. The handler receives exactly the kwargs it was dispatched with."""
    from stoa.ingest import jobkinds
    seen = {}

    def handler(**kwargs):
        seen.update(kwargs)
        return "ran"

    jobkinds.register("connector-sync", handler)
    result = jobkinds.dispatch("connector-sync", tenant="t1", job_id="j1")
    assert result == "ran"
    assert seen == {"tenant": "t1", "job_id": "j1"}
    assert "connector-sync" in jobkinds.registered_kinds()


def test_dispatch_unknown_kind_is_safe_noop():
    """An unknown/unregistered kind is a safe no-op returning None (matches the runner's historical
    if/elif fall-through) — it must never raise or mis-dispatch."""
    from stoa.ingest import jobkinds
    assert jobkinds.dispatch("does-not-exist", anything=1, more="x") is None


def test_resume_job_dispatches_analyze_via_registry(session_factory, monkeypatch):
    """Regression: the built-in analyze kind still routes to resume_analyze_job with byte-identical
    kwargs (storage/converter/llm/job_id/job_input) — proven by spying the target function."""
    from stoa.ingest import runner
    bid = _brain_id(session_factory)
    ji = {"raw_key": "k", "source_id": str(uuid.uuid4()), "brain_id": str(bid),
          "filename": "f.txt", "context_note": "", "denoise": False, "mode": "auto"}
    jid = _job(session_factory, bid, kind="analyze", job_input=ji)
    called = {}

    def spy(**kwargs):
        called.update(kwargs)

    monkeypatch.setattr(runner, "resume_analyze_job", spy)
    runner.resume_job(session_factory=session_factory, settings=Settings(_env_file=None),
                      storage="S", converter="C", llm="L", job_id=jid)
    assert called["job_id"] == jid
    assert called["job_input"] == ji
    assert called["storage"] == "S" and called["converter"] == "C" and called["llm"] == "L"


def test_resume_job_dispatches_reembed_via_registry(session_factory):
    """Regression mirroring test_ingest_runner::test_resume_job_dispatches_reembed_by_kind — the
    built-in reembed kind must still re-run through run_reembed_job (pin flips, job -> done), NOT be
    mis-routed. The critical byte-identical guard for the registry rewrite."""
    from stoa.ingest.runner import resume_job
    with session_factory() as s:
        brain = create_brain(s, name="b", embed_model_id="fake-embedding", embed_dim=None)
        s.flush()
        bid = brain.id
        job = IngestJob(brain_id=bid, kind="reembed", status="pending",
                        job_input={"embed_model_id": "ollama/bge-m3"}, max_attempts=3)
        s.add(job); s.flush()
        jid = job.id
        s.commit()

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
        assert s.get(IngestJob, jid).status == "done"


# --- Part B: per-tenant fairness hook -------------------------------------------------------

def test_default_fairness_reclaims_all(session_factory):
    """Default (no hook) -> should_claim is transparent -> the recovery sweep reclaims every
    orphaned job. Byte-identical to the pre-seam behavior."""
    from stoa.ingest.runner import recover_orphaned_jobs
    bid = _brain_id(session_factory)
    stale = _job(session_factory, bid, status="running", job_input={"k": "v"},
                 heartbeat_at=datetime.now(timezone.utc) - timedelta(minutes=10))
    reclaimed = []
    recover_orphaned_jobs(session_factory, Settings(_env_file=None),
                          _reschedule=lambda jid: reclaimed.append(jid))
    assert stale in reclaimed


def test_fairness_hook_skips_claim(session_factory):
    """An installed hook that returns False for a job defers its reclaim on this sweep (noisy-
    neighbor throttling): it is neither rescheduled nor flipped to pending — left 'running' for a
    peer / the next tick. Other tenants' jobs are unaffected."""
    from stoa.ingest.runner import recover_orphaned_jobs
    from stoa.ingest import jobkinds
    bid = _brain_id(session_factory)
    skip = _job(session_factory, bid, status="running", job_input={"k": "v"},
                heartbeat_at=datetime.now(timezone.utc) - timedelta(minutes=10))
    keep = _job(session_factory, bid, status="running", job_input={"k": "v"},
                heartbeat_at=datetime.now(timezone.utc) - timedelta(minutes=10))
    jobkinds.set_fairness_hook(lambda job: job.id != skip)
    reclaimed = []
    recover_orphaned_jobs(session_factory, Settings(_env_file=None),
                          _reschedule=lambda jid: reclaimed.append(jid))
    assert keep in reclaimed
    assert skip not in reclaimed
    with session_factory() as s:
        assert s.get(IngestJob, skip).status == "running"   # untouched — deferred
        assert s.get(IngestJob, keep).status == "pending"   # reclaimed


def test_fairness_hook_that_raises_degrades_fail_open(caplog):
    """A RAISING fairness hook is a non-security scheduling optimization gone wrong — it must degrade
    FAIL-OPEN (claim the job) and log, never propagate. If it propagated it would abort the whole
    recovery sweep and (on the un-wrapped startup sweep) fail app boot — for EVERY tenant, not just
    the noisy one. Worst case here: a noisy tenant isn't throttled for one sweep. should_claim -> True."""
    import logging
    from stoa.ingest import jobkinds

    class _Job:
        id = "job-123"

    def boom(job):
        raise RuntimeError("hook exploded")

    jobkinds.set_fairness_hook(boom)
    with caplog.at_level(logging.ERROR, logger="stoa.ingest.jobkinds"):
        assert jobkinds.should_claim(_Job()) is True   # fail-open: claim despite the raise
    assert any(r.levelno >= logging.ERROR for r in caplog.records)  # and it was logged, not swallowed


def test_recover_sweep_survives_raising_fairness_hook(session_factory):
    """End-to-end: a raising hook must not abort recover_orphaned_jobs — the orphaned job is still
    reclaimed (the sweep completes for everyone) rather than the exception killing recovery."""
    from stoa.ingest.runner import recover_orphaned_jobs
    from stoa.ingest import jobkinds
    bid = _brain_id(session_factory)
    orphan = _job(session_factory, bid, status="running", job_input={"k": "v"},
                  heartbeat_at=datetime.now(timezone.utc) - timedelta(minutes=10))

    def boom(job):
        raise RuntimeError("hook exploded")

    jobkinds.set_fairness_hook(boom)
    reclaimed = []
    recover_orphaned_jobs(session_factory, Settings(_env_file=None),
                          _reschedule=lambda jid: reclaimed.append(jid))
    assert orphan in reclaimed  # sweep completed + reclaimed despite the raising hook
