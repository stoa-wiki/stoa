"""The INERT background-job tenant-resolver seam.

Background jobs (analyze / commit / reanalyze / reembed) WRITE content rows AND their own
`ingest_jobs` bookkeeping on work sessions opened DOWNSTREAM of any request
identity, inside engine `run_with_retry`. When an external layer enforces per-tenant row isolation,
every such write must be scoped to the JOB's tenant. There is no externally-reachable hook between
"brain_id is known" and "the work session opens" (the MCP-ingest path is a RAW thread → contextvars
reset), so the ENGINE exposes an inert hook an external layer fills:
`runner.set_job_tenant_resolver(fn(session, brain_id) -> tenant | None)`. The runner
resolves the tenant once (on a short un-armed read session) and wraps EVERY session it opens — claim,
attempt-count, work, after-commit, retry/error, AND the DbProgressReporter's own writes — in
`db.tenant_scope(session, tenant)`.

DEFAULT (self-host): no resolver installed → tenant is None → tenant_scope is a documented
no-op → BYTE-IDENTICAL single-user (no SET LOCAL ever fires, no extra session is opened to resolve).

These tests mirror the existing seam tests (test_write_tenant_seam.py / test_tenant_scope.py) + the
runner tests (test_ingest_runner.py). They use a spy tenant-scope hook so no real RLS DB is needed:
the hook RECORDS (session, tenant) arms instead of running SET LOCAL.
"""
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from stoa import db
from stoa.config import Settings
from stoa.ingest import runner as R
from stoa.ingest.progress import DbProgressReporter
from stoa.ingest.runner import (
    claim_job,
    run_with_retry,
    set_job_tenant_resolver,
)
from stoa.ingest.schemas import IngestDigest, IngestResult
from stoa.models import Base, IngestJob, Source
from stoa.repository import create_brain


# ---- fixtures (mirror test_ingest_runner.py) ------------------------------------------------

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


@pytest.fixture()
def spy_scope_hook():
    """Install a spy tenant-scope hook that RECORDS every (session, tenant) arm instead of running
    SET LOCAL — so these tests need no real RLS DB. Always cleared afterwards."""
    arms: list[tuple[Session, uuid.UUID]] = []
    db.set_tenant_scope_hook(lambda session, tenant_id: arms.append((session, tenant_id)))
    try:
        yield arms
    finally:
        db.set_tenant_scope_hook(None)


@pytest.fixture(autouse=True)
def _clear_resolver():
    """Guarantee no resolver leaks across tests (the seam is a module global)."""
    set_job_tenant_resolver(None)
    yield
    set_job_tenant_resolver(None)


# ---- the seam itself: default None + set/clear round-trip -----------------------------------

def test_job_tenant_resolver_default_none():
    assert R._job_tenant_resolver is None


def test_set_and_clear_job_tenant_resolver():
    sentinel = lambda session, brain_id: None
    set_job_tenant_resolver(sentinel)
    try:
        assert R._job_tenant_resolver is sentinel
    finally:
        set_job_tenant_resolver(None)
    assert R._job_tenant_resolver is None


# ---- _resolve_job_tenant: None-when-no-resolver (no DB touched) + delegation -----------------

def test_resolve_job_tenant_none_when_no_resolver():
    # No resolver installed → returns None WITHOUT opening any session (byte-identical: OSS never
    # pays an extra DB roundtrip). A None session_factory proves no session is opened.
    assert R._resolve_job_tenant(session_factory=None, brain_id=uuid.uuid4()) is None


def test_resolve_job_tenant_delegates_brain_id_none_to_resolver(session_factory):
    # A resolver IS installed but brain_id is None → the engine delegates the decision to the
    # resolver (the contract: only "None when uninstalled"; a None brain_id is the resolver's
    # fail-closed concern — derive_tenant_for_job raises on it). Prove the resolver is CALLED with None.
    seen = []

    def resolver(session, brain_id):
        seen.append(brain_id)
        return None

    set_job_tenant_resolver(resolver)
    assert R._resolve_job_tenant(session_factory=session_factory, brain_id=None) is None
    assert seen == [None]   # engine delegated, did not silently short-circuit


def test_resolve_job_tenant_delegates_to_installed_resolver(session_factory):
    tid = uuid.uuid4()
    bid = _brain_id(session_factory)
    seen = []

    def resolver(session, brain_id):
        seen.append((isinstance(session, Session), brain_id))
        return tid

    set_job_tenant_resolver(resolver)
    got = R._resolve_job_tenant(session_factory=session_factory, brain_id=bid)
    assert got == tid
    assert seen == [(True, bid)]   # called with a real Session + the brain_id


# ---- DbProgressReporter arms its own (Tier-3 ingest_jobs) writes -----------------------------

def test_progress_reporter_arms_writes_to_tenant(session_factory, spy_scope_hook):
    tid = uuid.uuid4()
    bid = _brain_id(session_factory)
    jid = _job(session_factory, bid)
    DbProgressReporter(session_factory, jid, tenant=tid).stage("convert", "converting")
    # the reporter's own ingest_jobs write was armed to the job's tenant
    assert any(t == tid for _s, t in spy_scope_hook), "reporter write must be armed to the tenant"


def test_progress_reporter_default_tenant_none_is_noop(session_factory, spy_scope_hook):
    bid = _brain_id(session_factory)
    jid = _job(session_factory, bid)
    DbProgressReporter(session_factory, jid).stage("convert", "converting")   # no tenant
    assert spy_scope_hook == [], "no tenant → no arm → byte-identical"


# ---- claim_job arms its Tier-3 UPDATE --------------------------------------------------------

def test_claim_job_arms_when_tenant_given(session_factory, spy_scope_hook):
    tid = uuid.uuid4()
    bid = _brain_id(session_factory)
    jid = _job(session_factory, bid)
    assert claim_job(session_factory, jid, tenant=tid) is True
    assert any(t == tid for _s, t in spy_scope_hook), "claim UPDATE must be armed to the tenant"


def test_claim_job_default_tenant_none_is_noop(session_factory, spy_scope_hook):
    bid = _brain_id(session_factory)
    jid = _job(session_factory, bid)
    assert claim_job(session_factory, jid) is True     # no tenant kwarg → byte-identical
    assert spy_scope_hook == []


# ---- run_with_retry: resolves + arms EVERY session when a resolver is installed --------------

def test_run_with_retry_resolves_and_arms_all_sessions(session_factory, spy_scope_hook):
    tid = uuid.uuid4()
    bid = _brain_id(session_factory)
    jid = _job(session_factory, bid, max_attempts=3, job_input={"k": "v"})

    resolved = []

    def resolver(session, brain_id):
        resolved.append(brain_id)
        return tid

    set_job_tenant_resolver(resolver)

    marker = uuid.uuid4()

    def work(session, reporter, resume):
        # exercise the work session + a mid-run reporter write (its own session)
        reporter.stage("convert", "x")
        session.add(Source(id=marker, brain_id=bid, title="t", storage_uri="s3://x"))
        session.flush()
        return IngestResult(source_id=marker, digest=IngestDigest(), committed=True)

    after = []

    def after_commit(session, result):
        after.append(result.source_id)

    run_with_retry(session_factory, Settings(_env_file=None), jid, work,
                   resumable=True, brain_id=bid, after_commit=after_commit, _sleep=lambda s: None)

    # the resolver was consulted with the job's brain_id
    assert resolved and resolved[0] == bid
    # EVERY armed session carried the resolved tenant (claim, attempt-count, reporter, work,
    # after-commit) — never a stray None while a resolver is installed
    assert spy_scope_hook, "some session must have been armed"
    assert all(t == tid for _s, t in spy_scope_hook), "every arm must be the job's tenant"
    # the job still completed correctly (behavior preserved on top of the arm)
    with session_factory() as s:
        job = s.get(IngestJob, jid)
        assert job.status == "done"
        assert s.get(Source, marker) is not None
    assert after == [marker]   # after_commit still ran


def test_run_with_retry_byte_identical_when_no_resolver(session_factory, spy_scope_hook):
    """DEFAULT (OSS): no resolver → tenant None → NO session is ever armed (no SET LOCAL fires) and
    the job runs exactly as it always has."""
    bid = _brain_id(session_factory)
    jid = _job(session_factory, bid, max_attempts=3, job_input={"k": "v"})
    marker = uuid.uuid4()

    def work(session, reporter, resume):
        reporter.stage("convert", "x")
        session.add(Source(id=marker, brain_id=bid, title="t", storage_uri="s3://x"))
        session.flush()
        return IngestResult(source_id=marker, digest=IngestDigest(new_entities=1), committed=True)

    run_with_retry(session_factory, Settings(_env_file=None), jid, work,
                   resumable=True, brain_id=bid, _sleep=lambda s: None)

    assert spy_scope_hook == [], "no resolver → NOTHING armed → byte-identical single-user"
    with session_factory() as s:
        job = s.get(IngestJob, jid)
        assert job.status == "done"
        assert job.source_id == marker
        assert job.result["new_entities"] == 1
        assert s.get(Source, marker) is not None


def test_run_with_retry_arms_the_error_path_too(session_factory, spy_scope_hook):
    """A fatal job surfaces its error via reporter.error — a Tier-3 ingest_jobs write that must ALSO
    be armed to the tenant (else the error write fails the wall / lands NULL-tenant)."""
    tid = uuid.uuid4()
    bid = _brain_id(session_factory)
    jid = _job(session_factory, bid, max_attempts=3, job_input={"k": "v"})
    set_job_tenant_resolver(lambda session, brain_id: tid)

    def work(session, reporter, resume):
        from stoa.ingest.extract import ExtractionError
        raise ExtractionError("no graph")

    run_with_retry(session_factory, Settings(_env_file=None), jid, work,
                   resumable=True, brain_id=bid, _sleep=lambda s: None)

    assert spy_scope_hook, "the claim + error-report writes must have been armed"
    assert all(t == tid for _s, t in spy_scope_hook)
    with session_factory() as s:
        assert s.get(IngestJob, jid).status == "error"
