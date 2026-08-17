"""Background runners for ingestion jobs.

Each runner is a pure function dispatched via FastAPI BackgroundTasks AFTER the HTTP
response is sent. Because the request-scoped session is already closed by then, runners
receive a session factory (resolved in the route while dependency-overrides are active,
so tests point them at the test DB) and open their own session for the pipeline work.

Progress is written through a DbProgressReporter (its own short transactions). The
terminal 'done' write, however, is committed on the SAME session as the pipeline work,
inside its session_scope — so the pipeline data and the 'done' status commit atomically.
This closes the crash window between "work committed" and "job marked done" that would
otherwise leave a succeeded job in 'running' for the recovery sweep to re-run (PK conflict
in review mode / duplication in auto mode).

A job is driven through `run_with_retry`, which (1) atomically CLAIMS the job so two
instances never run it concurrently, (2) runs the work from its checkpoint, and (3) on
failure CLASSIFIES the error: recoverable + attempts remaining → backoff + retry; fatal or
exhausted → surface a calm user message. `recover_orphaned_jobs` reclaims jobs orphaned by
a crash (stale heartbeat) or due retries, skipping any a healthy peer still owns.
"""
from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from stoa.config import Settings
from stoa.db import apply_session_open_hook, session_scope, tenant_scope
from stoa.ingest.extract import ExtractionError
from stoa.ingest.pipeline import ResumeState, commit_staged, ingest, reanalyze_staged
from stoa.ingest.progress import DbProgressReporter
from stoa.ingest.retry import backoff_delay, is_recoverable
from stoa.ingest.schemas import IngestResult
from stoa.ingest.stages import Stage
from stoa.ingest import jobkinds
from stoa.bundle.hook import write_through_safe
from stoa.models import Chunk, IngestJob, Node, Page, Source
from stoa.providers.document import DocumentConverter
from stoa.providers.llm import LLMProvider
from stoa.providers.storage import StorageProvider

# Same message the synchronous route used to return as a 422; preserved as the job error.
EXTRACTION_ERROR_DETAIL = (
    "Could not extract a knowledge graph from this document. "
    "Check the LLM provider is configured and the document has readable text."
)


# --- Background-job tenant resolver seam ----------------------------------------------------
# THE PROBLEM (verified against real code): background jobs (analyze / commit /
# reanalyze / reembed + the recovery sweep) open their OWN work sessions DOWNSTREAM of any request
# identity — inside run_with_retry (the work + attempt-count + retry/error sessions), inside claim_job
# (the claim UPDATE), and inside DbProgressReporter (each progress write). EVERY one of those touches
# RLS-walled tables: the content rows AND `ingest_jobs` itself. Under tenant-isolating RLS each write
# MUST be scoped to the JOB's tenant (SET LOCAL app.current_tenant), or it fails the wall (outage) or
# lands NULL-tenant (invisible forever). There is NO externally-reachable hook between "brain_id is
# known" and "the work session opens" — and the MCP-ingest path is a RAW thread (contextvars reset), so
# a contextvar bridge is structurally broken (see mcp/tools.py:323-330). So the ENGINE ships this
# inert hook an external layer fills to resolve + arm each background work session's tenant.
#
# THE SHAPE:
#   _job_tenant_resolver: Callable[[Session, uuid.UUID], uuid.UUID | None] | None = None
#   set_job_tenant_resolver(fn)   # inert default None → arms nothing → byte-identical self-host
# The runner resolves the tenant ONCE, on a short un-armed read session (the resolver reads only
# pre-tenant tables — brains/identities — so it works before any arm), then threads the resolved tenant
# into run_with_retry, which wraps EVERY session it opens (claim, attempt-count, work, after-commit,
# retry/error) in db.tenant_scope(session, tenant) AND constructs the DbProgressReporter with the tenant
# so its own ingest_jobs writes are armed too. tenant is None when no resolver is installed → tenant_scope
# is a documented no-op → BYTE-IDENTICAL single-user (the engine never installs a resolver; no extra
# read session is opened, no SET LOCAL ever fires). Mirrors the pipeline seam
# (set_synthesis_llm_resolver / set_write_tenant_resolver) exactly: one process-wide hook,
# NOT a ContextVar (the raw-thread reason above is why a contextvar can't serve this at all).
_job_tenant_resolver: "Callable[[Session, uuid.UUID], uuid.UUID | None] | None" = None


def set_job_tenant_resolver(
        fn: "Callable[[Session, uuid.UUID], uuid.UUID | None] | None") -> None:
    """Install (or clear, with fn=None) the background-job tenant resolver. An external layer installs
    a resolver (brain_id → owner → tenant) so run_with_retry arms every session it opens to
    the job's tenant; the default None keeps the engine a no-op (byte-identical self-host)."""
    global _job_tenant_resolver
    _job_tenant_resolver = fn


def _resolve_job_tenant(*, session_factory: "sessionmaker[Session]",
                        brain_id: "uuid.UUID | None") -> "uuid.UUID | None":
    """Resolve the tenant for a background job, given the job's brain_id. No resolver installed
    (self-host) → None WITHOUT opening any session (no extra DB roundtrip, byte-identical). An
    installed resolver is consulted on a short UN-armed read session — it reads only pre-tenant
    tables (brains/identities), so it resolves BEFORE any session is armed. The resolver
    owns the fail-closed policy (a strict resolver RAISES on an unknown/ownerless/None
    brain rather than returning None — an outage beats a NULL-tenant/cross-tenant write); the engine
    only supplies the chokepoint + the un-armed session, and never silently short-circuits a None
    brain_id when a resolver is present."""
    resolver = _job_tenant_resolver
    if resolver is None:
        return None
    with session_scope(session_factory) as s:
        return resolver(s, brain_id)


# --- Write-job LLM resolver seam (mirrors _job_tenant_resolver) -----------------------------
# A background WRITE job (analyze: EXTRACT/RECONCILE; commit: embed the graph; reanalyze: re-stage) runs on
# the provider passed to its runner. Default None = self-host BYTE-IDENTICAL: that passed provider is used
# unchanged, no session opened. An external layer installs a resolver that returns a per-tenant provider
# (built from the JOB'S tenant's own model key) so a background write job runs on the OWNER's key — resolved
# at WORKER time from the job's brain_id, NOT closed over at dispatch time (a durable queue may rebuild the
# job worker-side, so the provider must be reconstructable from brain_id/tenant). The engine resolves the
# tenant via the SAME _resolve_job_tenant the DB writes use, so the provider's tenant CANNOT drift from the
# write tenant, and hands the resolver an already-armed session + that tenant — the resolver only builds.
# One process-wide hook, NOT a ContextVar (the MCP raw-thread reason applies here too).
_write_job_llm_resolver: "Callable[[Session, uuid.UUID | None, LLMProvider], LLMProvider] | None" = None


def set_write_job_llm_resolver(
        fn: "Callable[[Session, uuid.UUID | None, LLMProvider], LLMProvider] | None") -> None:
    """Install (or clear, with fn=None) the write-job LLM resolver: `(session, tenant, default_llm) ->
    LLMProvider`. The default None keeps the engine a no-op (byte-identical self-host)."""
    global _write_job_llm_resolver
    _write_job_llm_resolver = fn


def get_write_job_llm_resolver() -> "Callable[[Session, uuid.UUID | None, LLMProvider], LLMProvider] | None":
    """The installed write-job LLM resolver, or None (default: run on the passed provider)."""
    return _write_job_llm_resolver


def _resolve_write_job_llm(*, session_factory: "sessionmaker[Session]",
                           brain_id: "uuid.UUID | None", default_llm: "LLMProvider") -> "LLMProvider":
    """Resolve the LLMProvider a write job runs on. No resolver installed (self-host) → return `default_llm`
    WITHOUT opening any session (byte-identical). Installed → resolve the job's tenant via the SAME
    `_resolve_job_tenant(brain_id)` the DB writes use (no drift), open a short session armed to that tenant,
    and let the resolver build the per-tenant provider on it. The resolver owns fail-loud on a keyless tenant
    (raising a ProviderError), surfaced synchronously at the MCP request boundary and, as defense-in-depth,
    as a clean job error at worker time."""
    resolver = _write_job_llm_resolver
    if resolver is None:
        return default_llm
    tenant = _resolve_job_tenant(session_factory=session_factory, brain_id=brain_id)
    with session_scope(session_factory) as s, tenant_scope(s, tenant):
        return resolver(s, tenant, default_llm)


def _digest_dict(result: IngestResult) -> dict:
    """Serialize an IngestResult into the IngestOut-shaped payload stored on the job."""
    d = result.digest
    return {
        "source_id": str(result.source_id),
        "committed": result.committed,
        "new_entities": d.new_entities,
        "updated_entities": d.updated_entities,
        "new_claims": d.new_claims,
        "contradictions": d.contradictions,
        "pages_written": d.pages_written,
        "merged_from_siblings": d.merged_from_siblings,   # Part E: honest dedup count
    }


def _mark_done(session: Session, job_id: uuid.UUID, result_dict: dict) -> None:
    """Set a job's terminal 'done' state on the given (work) session, so it commits atomically
    with the pipeline writes. Mirrors DbProgressReporter.done but uses the caller's session — the
    Source was added+flushed within this same session, so setting source_id here is FK-safe."""
    job = session.get(IngestJob, job_id)
    if job is None:
        return
    src = result_dict.get("source_id")
    job.status = "done"
    job.stage = Stage.DONE
    job.step_i = 0
    job.step_n = 0
    job.detail = ""
    job.result = result_dict
    job.source_id = uuid.UUID(src) if src else None


def claim_job(session_factory: sessionmaker[Session], job_id: uuid.UUID,
              tenant: "uuid.UUID | None" = None) -> bool:
    """Atomically take ownership so two instances never run the same job. The conditional
    UPDATE is a compare-and-swap: only a job in pending/retrying can be claimed; exactly one
    racing worker's UPDATE affects a row, the rest see rowcount 0 and back off.

    `ingest_jobs` is an RLS-walled table, so the claim UPDATE is armed to the job's
    tenant (db.tenant_scope). Default tenant=None (self-host) → no-op → byte-identical."""
    with session_scope(session_factory) as session, tenant_scope(session, tenant):
        result = session.execute(
            update(IngestJob)
            .where(IngestJob.id == job_id, IngestJob.status.in_(("pending", "retrying")))
            .values(status="running", heartbeat_at=datetime.now(timezone.utc))
        )
        return result.rowcount == 1


def _resume_state_for(job: IngestJob) -> ResumeState | None:
    cp = job.checkpoint or None
    if not cp:
        return None
    return ResumeState(completed=set(cp.get("completed", [])), outputs=dict(cp.get("outputs", {})))


# Message for a file that converted-but-couldn't-be-read (corrupt, encrypted, or image-only).
CONVERSION_ERROR_DETAIL = (
    "Couldn't read this file — it may be corrupted, password-protected, or a scanned image "
    "with no selectable text."
)


def _user_message_for(exc: BaseException) -> str:
    if isinstance(exc, ExtractionError):
        return EXTRACTION_ERROR_DETAIL
    # Typed provider errors already carry an actionable, user-facing message (bad key, wrong
    # model id, can't reach the endpoint) — surface it directly instead of the generic fallback.
    from stoa.providers.errors import ProviderError
    if isinstance(exc, ProviderError):
        return str(exc)
    # MarkItDown wraps unreadable/corrupt files in FileConversionException; a binary file read
    # as text raises UnicodeDecodeError. Match the conversion exception by class name so we
    # don't import markitdown internals into the runner.
    if type(exc).__name__ == "FileConversionException" or isinstance(exc, UnicodeDecodeError):
        return CONVERSION_ERROR_DETAIL
    return "Something went wrong processing this document. You can retry."


def _heartbeat_ticker(reporter: DbProgressReporter, interval: float, stop: "threading.Event") -> None:
    """Refresh the job's heartbeat every `interval`s while work runs, so a long single stage
    (e.g. a slow LLM extract) isn't falsely reclaimed by the recovery sweep. stop.wait returns
    True when cancellation is requested, ending the loop."""
    while not stop.wait(interval):
        reporter.heartbeat()


def run_with_retry(session_factory: sessionmaker[Session], settings: Settings,
                   job_id: uuid.UUID, work, *, resumable: bool,
                   brain_id: "uuid.UUID | None" = None,
                   after_commit: "Callable[[Session, IngestResult], None] | None" = None,
                   _sleep: Callable[[float], None] | None = None) -> None:
    """Claim the job, run work(session, reporter, resume), and on failure classify:
    recoverable + attempts remaining → backoff + retry (resuming from checkpoint); else → error.
    `_sleep` is injectable so tests run synchronously without real delays.
    `after_commit` is an optional best-effort hook called in its OWN session AFTER the pipeline
    + 'done' have committed; it runs only on the success path and must never raise (callers wrap
    it best-effort so any failure is swallowed and logged, never rolling back committed work).

    Tenant arming: `brain_id` is the value the driver derives the job's tenant from.
    We resolve it ONCE up-front on a short un-armed read session (`_resolve_job_tenant`) — no resolver
    installed (self-host) → None, no session opened → byte-identical — then arm EVERY session this driver
    opens (claim, attempt-count, work + 'done', after-commit, retry-status) in `db.tenant_scope`, and
    construct the DbProgressReporter with the same tenant so its OWN `ingest_jobs` writes (RLS-walled) are
    armed too. tenant=None → tenant_scope is a documented no-op. Resolution happens BEFORE claim so the
    claim UPDATE is itself armed; if the resolver fails closed (raises for an
    unknown/ownerless brain) it propagates loud here, before any write — the intended fail-closed."""
    sleep = _sleep or time.sleep
    tenant = _resolve_job_tenant(session_factory=session_factory, brain_id=brain_id)
    if not claim_job(session_factory, job_id, tenant=tenant):
        return  # a peer owns it

    reporter = DbProgressReporter(session_factory, job_id, tenant=tenant)
    # Count the attempt as it STARTS (so attempts reflects tries made, exhaustion is detected
    # correctly, and a crash mid-run still leaves an accurate count) and capture the resume
    # point from the checkpoint a prior attempt persisted.
    with session_scope(session_factory) as s, tenant_scope(s, tenant):
        job = s.get(IngestJob, job_id)
        resume = _resume_state_for(job) if resumable else None
        job.attempts += 1
        attempts = job.attempts
        max_attempts = job.max_attempts

    # Refresh the heartbeat every interval while work runs (regardless of stage transitions), so
    # a long single stage — e.g. a slow LLM extract with no intervening step() — isn't falsely
    # reclaimed by the recovery sweep. The ticker MUST stop before any backoff sleep / recursive
    # retry (so nested attempts don't stack tickers) and on the success and fatal-error paths;
    # we stop it explicitly in the except (before backoff/recursion) and again in the finally.
    stop = threading.Event()
    ticker = threading.Thread(
        target=_heartbeat_ticker, daemon=True,
        args=(reporter, settings.ingest_job_heartbeat_interval, stop))
    ticker.start()
    try:
        committed_result = None
        with session_scope(session_factory) as session, tenant_scope(session, tenant):
            result = work(session, reporter, resume)
            # Mark the job done in the SAME transaction as the pipeline writes so data and the
            # terminal 'done' status commit atomically. This eliminates the crash window between
            # "work committed" and "job marked done" that would otherwise leave a succeeded job
            # in 'running', causing the recovery sweep to re-run it (PK conflict / duplication).
            if result is not None:
                _mark_done(session, job_id, _digest_dict(result))
                committed_result = result
        # work + 'done' have committed. Run the best-effort bundle write-through in its OWN
        # session so a bundle-write failure can never roll back the committed pipeline data.
        # Wrapped so that even a failure writing the best-effort Event can never escape into the
        # retry/error classifier and corrupt the already-'done' job.
        if committed_result is not None and after_commit is not None:
            try:
                with session_scope(session_factory) as s2, tenant_scope(s2, tenant):
                    after_commit(s2, committed_result)
            except Exception:  # noqa: BLE001 — hook failure must not corrupt the committed job
                pass
        return
    except Exception as exc:  # noqa: BLE001 — classify, then retry or surface
        stop.set()  # stop THIS attempt's ticker before any backoff sleep / recursive retry
        if is_recoverable(exc) and attempts < max_attempts:
            delay = backoff_delay(attempts - 1, base=settings.ingest_retry_backoff_base,
                                  cap=settings.ingest_retry_backoff_cap)
            with session_scope(session_factory) as s, tenant_scope(s, tenant):
                job = s.get(IngestJob, job_id)
                job.status = "retrying"
                job.heartbeat_at = None
                job.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
            sleep(delay)
            run_with_retry(session_factory, settings, job_id, work,
                           resumable=resumable, brain_id=brain_id, after_commit=after_commit,
                           _sleep=_sleep)
        else:
            reporter.error(_user_message_for(exc))
    finally:
        stop.set()  # also stop on the success path (and a no-op safety net otherwise)


def recover_orphaned_jobs(session_factory: sessionmaker[Session], settings: Settings,
                          _reschedule: Callable[[uuid.UUID], None] | None = None) -> None:
    """Reschedule jobs orphaned by a crash/restart; never touch a job a healthy peer is actively
    running (fresh heartbeat). Idempotent — safe on every boot + periodic tick."""
    reschedule = _reschedule or (lambda jid: None)
    stale_before = datetime.now(timezone.utc) - timedelta(seconds=settings.ingest_job_stale_after)
    now = datetime.now(timezone.utc)
    retry_ids = []
    with session_scope(session_factory) as session:
        orphaned = session.execute(
            select(IngestJob).where(
                ((IngestJob.status == "running")
                 & ((IngestJob.heartbeat_at.is_(None)) | (IngestJob.heartbeat_at < stale_before)))
                | ((IngestJob.status == "retrying") & (IngestJob.next_retry_at <= now))
            )
        ).scalars().all()
        for job in orphaned:
            # Per-tenant fairness seam: an installed hook may defer a noisy tenant's job to a later
            # tick (returns False); default hook == claim all -> byte-identical. A deferred job is
            # left untouched ('running') for a healthy peer / the next sweep.
            if not jobkinds.should_claim(job):
                continue
            if job.job_input is None:
                job.status = "error"
                job.error_detail = "This job was interrupted and cannot be resumed. Please re-upload."
            else:
                job.status = "pending"
                job.heartbeat_at = None
                retry_ids.append(job.id)
    for jid in retry_ids:
        reschedule(jid)


def run_analyze_job(*, session_factory: sessionmaker[Session], settings: Settings,
                    storage: StorageProvider, converter: DocumentConverter, llm: LLMProvider,
                    job_id: uuid.UUID, brain_id: uuid.UUID, filename: str, raw_bytes: bytes,
                    context_note: str, denoise: bool, mode: str, description: str = "",
                    source_id: uuid.UUID | None = None, added_by_id: str | None = None) -> None:
    # Run EXTRACT/RECONCILE/embed on the provider resolved from the JOB'S tenant (an installed resolver
    # returns the owner-tenant's BYO-keyed, tenant-stamped provider; default None → `llm` unchanged, byte-
    # identical). Resolved at WORKER time from brain_id so a durable-queue rebuild reconstructs it identically
    # (RT-6). A keyless tenant raises a ProviderError — the request-time pre-flight (mcp/tools.py) normally
    # catches it; here (rare mid-flight edge) write a CLEAN job error, mirroring resume_analyze_job.
    from stoa.providers.errors import ProviderError
    try:
        write_llm = _resolve_write_job_llm(session_factory=session_factory, brain_id=brain_id,
                                           default_llm=llm)
    except ProviderError as exc:
        tenant = _resolve_job_tenant(session_factory=session_factory, brain_id=brain_id)
        DbProgressReporter(session_factory, job_id, tenant=tenant).error(_user_message_for(exc))
        return

    def work(session, reporter, resume):
        return ingest(session=session, settings=settings, storage=storage, converter=converter,
                      llm=write_llm, brain_id=brain_id, filename=filename, raw_bytes=raw_bytes,
                      context_note=context_note, description=description, denoise=denoise,
                      mode=mode, reporter=reporter, source_id=source_id,
                      added_by_id=added_by_id, resume=resume)

    def after_commit(session, result):
        if result.committed:
            write_through_safe(session, storage, brain_id,
                               embedding_model_id=write_llm.embedding_model_id,
                               touched_node_ids=result.touched_node_ids)

    run_with_retry(session_factory, settings, job_id, work, resumable=True,
                   brain_id=brain_id, after_commit=after_commit)


def resume_analyze_job(*, session_factory: sessionmaker[Session], settings: Settings,
                       storage: StorageProvider, converter: DocumentConverter, llm: LLMProvider,
                       job_id: uuid.UUID, job_input: dict) -> None:
    """Reconstruct and run an analyze job from its persisted job_input — the shared mapping used
    by BOTH the manual-retry endpoint and the recovery sweep (no re-upload). If the raw bytes are
    gone, mark the job a calm error instead of raising (the read happens before run_with_retry,
    so the driver's classifier wouldn't otherwise see it)."""
    brain_id = uuid.UUID(job_input["brain_id"])
    try:
        raw = storage.get(job_input["raw_key"])
    except KeyError:
        # This early-error write to `ingest_jobs` (RLS-walled) happens BEFORE run_with_retry, so it
        # arms its own reporter to the job's tenant (resolved from brain_id) — else the error write
        # fails the RLS wall / lands NULL-tenant under tenant isolation. tenant None (self-host) → no-op.
        tenant = _resolve_job_tenant(session_factory=session_factory, brain_id=brain_id)
        DbProgressReporter(session_factory, job_id, tenant=tenant).error(
            "The uploaded file is no longer available to retry. Please re-upload.")
        return
    run_analyze_job(
        session_factory=session_factory, settings=settings, storage=storage, converter=converter,
        llm=llm, job_id=job_id, brain_id=brain_id,
        filename=job_input["filename"], raw_bytes=raw, context_note=job_input["context_note"],
        description=job_input.get("description", ""),
        denoise=job_input["denoise"], mode=job_input["mode"],
        source_id=uuid.UUID(job_input["source_id"]),
        added_by_id=job_input.get("added_by_id"),
    )


def resume_job(*, session_factory: sessionmaker[Session], settings: Settings,
               storage: StorageProvider, converter: DocumentConverter, llm: LLMProvider,
               job_id: uuid.UUID) -> None:
    """Kind-aware resume for the recovery sweep: reconstruct + re-run an orphaned job from its
    persisted state, dispatching by kind. analyze → resume_analyze_job (rebuilds from the stored
    upload); reembed → run_reembed_job (re-run from scratch is safe — the job is atomic, nothing
    committed on failure). Jobs with no job_input never reach here (recover_orphaned_jobs errors
    them first). An unknown kind is left untouched (no-op) rather than mis-dispatched."""
    with session_factory() as s:
        apply_session_open_hook(s)  # session-open seam: scopes this READ session to a tenant (no-op by default)
        job = s.get(IngestJob, job_id)
        kind = job.kind if job else None
        ji = job.job_input if job else None
        brain_id = job.brain_id if job else None
    if not ji:
        return
    # NEW-1 fix (1a): the driving job row is READ FIRST (above), before any work session is opened —
    # so on the write/resume path the tenant IS derivable (from job.brain_id) by the time the work
    # runs. Previously the argument-free session-open hook fired at session-open, before this read,
    # so the tenant was unknown when it ran (the chicken-and-egg). This reorder is the structural
    # half of the fix; it is byte-identical on self-host (nothing here changes what dispatch does).
    #
    # The tenant_scope BRACKET (the other half) does NOT belong at THIS level: resume_job does no
    # DB work itself — it delegates to jobkinds.dispatch, which opens its OWN work sessions downstream
    # (via the session_factory it's handed) inside the dispatched handler. `s` above is a short read
    # session that is already CLOSED at this point, so wrapping dispatch in tenant_scope(s, ...) would
    # scope a dead session while the real work sessions got none — false confidence for a seam
    # author. The per-work-session tenant scoping is therefore applied DOWNSTREAM, where dispatch
    # actually opens its session (threading tenant into the dispatch signature).
    # The seam itself is `db.tenant_scope`, exposed + tested at the db.py level (test_tenant_scope.py);
    # resume_job's job is only to read the row first so the tenant is derivable there.
    #
    # Dispatch by kind through the registry (the job-kind seam): built-in kinds behave byte-identically; an
    # externally-registered kind resumes with no change here; an UNKNOWN kind is a safe no-op (matches
    # the historical if/elif fall-through — such jobs have no job_input and never reach here anyway).
    jobkinds.dispatch(
        kind, session_factory=session_factory, settings=settings, storage=storage,
        converter=converter, llm=llm, job_id=job_id, brain_id=brain_id, job_input=ji)


def run_commit_job(*, session_factory: sessionmaker[Session], settings: Settings,
                   storage: StorageProvider, llm: LLMProvider, job_id: uuid.UUID,
                   source_id: uuid.UUID, exclude_entities: list[str] | None,
                   exclude_claims: list[str] | None, merges: dict[str, str] | None = None,
                   description: str | None = None, brain_id: "uuid.UUID | None" = None) -> None:
    # The commit runner is where ALL embeddings run — resolve the provider from the JOB'S tenant
    # so the commit-time embeddings run on the brain OWNER's key (owner-pays), not the caller's (an installed
    # resolver returns the owner-tenant provider; default None → `llm` unchanged, byte-identical). Same
    # keyless clean-error guard as run_analyze_job (the worker-time defense-in-depth).
    from stoa.providers.errors import ProviderError
    try:
        write_llm = _resolve_write_job_llm(session_factory=session_factory, brain_id=brain_id,
                                           default_llm=llm)
    except ProviderError as exc:
        tenant = _resolve_job_tenant(session_factory=session_factory, brain_id=brain_id)
        DbProgressReporter(session_factory, job_id, tenant=tenant).error(_user_message_for(exc))
        return

    def work(session, reporter, resume):
        return commit_staged(session=session, settings=settings, llm=write_llm, source_id=source_id,
                             exclude_entities=exclude_entities, exclude_claims=exclude_claims,
                             merges=merges, description=description, reporter=reporter)

    def after_commit(session, result):
        if not result.committed:
            return
        src = session.get(Source, result.source_id)
        if src is not None:
            write_through_safe(session, storage, src.brain_id,
                               embedding_model_id=write_llm.embedding_model_id,
                               touched_node_ids=result.touched_node_ids)

    run_with_retry(session_factory, settings, job_id, work, resumable=False,
                   brain_id=brain_id, after_commit=after_commit)


def run_reanalyze_job(*, session_factory: sessionmaker[Session], settings: Settings,
                      llm: LLMProvider, job_id: uuid.UUID, source_id: uuid.UUID,
                      instructions: str, brain_id: "uuid.UUID | None" = None) -> None:
    # Re-stage on the provider resolved from the JOB'S tenant (owner-pays), same keyless
    # clean-error guard as run_analyze_job / run_commit_job. Default None → `llm` unchanged, byte-identical.
    from stoa.providers.errors import ProviderError
    try:
        write_llm = _resolve_write_job_llm(session_factory=session_factory, brain_id=brain_id,
                                           default_llm=llm)
    except ProviderError as exc:
        tenant = _resolve_job_tenant(session_factory=session_factory, brain_id=brain_id)
        DbProgressReporter(session_factory, job_id, tenant=tenant).error(_user_message_for(exc))
        return

    def work(session, reporter, resume):
        return reanalyze_staged(session=session, settings=settings, llm=write_llm, source_id=source_id,
                                instructions=instructions, reporter=reporter)
    run_with_retry(session_factory, settings, job_id, work, resumable=False, brain_id=brain_id)


def reembed_brain(*, session: Session, settings: Settings, llm: LLMProvider,
                  brain_id: uuid.UUID, target_model_id: str,
                  reporter: "DbProgressReporter | None" = None,
                  job_id: uuid.UUID | None = None) -> int:
    """Atomically re-embed every chunk/node/page of a brain under `target_model_id` and flip the
    brain's pinned embedder. Runs in the caller's transaction — on any exception the whole thing
    rolls back, so the brain is never left half-embedded under two models (old vectors intact).
    Returns the number of rows re-embedded. When `job_id` is given, marks the job 'done' in THIS
    transaction (atomic with the re-embed writes)."""
    from stoa.models import Brain
    from stoa.providers.embedder import BrainEmbedder
    from stoa.providers.models import embedder_dim

    brain = session.get(Brain, brain_id)
    if brain is None:
        raise ValueError(f"brain {brain_id} not found")
    # Flip the pin FIRST so BrainEmbedder binds + validates against the NEW model/dim. Stamp the
    # known dim from metadata; if unknown, clear it so the first embed stamps it lazily.
    brain.embed_model_id = target_model_id
    brain.embed_dim = embedder_dim(target_model_id)
    embedder = BrainEmbedder(llm, brain)

    if reporter is not None:
        reporter.stage(Stage.EMBED, f"re-embedding · {target_model_id}")
    chunks = list(session.execute(select(Chunk).where(Chunk.brain_id == brain_id)).scalars())
    nodes = list(session.execute(select(Node).where(Node.brain_id == brain_id)).scalars())
    pages = list(session.execute(select(Page).where(Page.brain_id == brain_id)).scalars())
    total = len(chunks) + len(nodes) + len(pages)
    count = 0

    def _store(obj, vec):
        # The new model may produce a DIFFERENT dimension than the old vector. pgvector's SQLAlchemy
        # type compares the old vs. new value (numpy ==) during the unit-of-work dirty check, which
        # raises "operands could not be broadcast together" when the dims differ. Expire the loaded
        # attribute first so there's no old value to compare against — the assignment is then a clean
        # write. (The brain's vector columns are dimensionless, so the DB accepts the new dim.)
        session.expire(obj, ["embedding"])
        obj.embedding = vec

    for ch in chunks:
        count += 1
        if reporter is not None:
            reporter.step(count, total, f"re-embedding {count}/{total} · {target_model_id}")
        _store(ch, embedder.embed(ch.text))
    for nd in nodes:
        count += 1
        if reporter is not None:
            reporter.step(count, total, f"re-embedding {count}/{total} · {target_model_id}")
        _store(nd, embedder.embed((nd.name or "") + " " + (nd.summary or "")))
    for pg in pages:
        count += 1
        if reporter is not None:
            reporter.step(count, total, f"re-embedding {count}/{total} · {target_model_id}")
        _store(pg, embedder.embed(pg.body))
    session.flush()
    if job_id is not None:
        _mark_reembed_done(session, job_id, {"reembedded": count, "embed_model_id": target_model_id,
                                             "embed_dim": brain.embed_dim})
    return count


def _mark_reembed_done(session: Session, job_id: uuid.UUID, result: dict) -> None:
    """Terminal 'done' for a re-embed job, set on the WORK session so it commits atomically with the
    re-embed writes (mirrors _mark_done but for the no-source reembed digest)."""
    job = session.get(IngestJob, job_id)
    if job is None:
        return
    job.status = "done"
    job.stage = Stage.DONE
    job.step_i = 0
    job.step_n = 0
    job.detail = ""
    job.result = result


def run_reembed_job(*, session_factory: sessionmaker[Session], settings: Settings,
                    llm: LLMProvider, job_id: uuid.UUID, brain_id: uuid.UUID,
                    target_model_id: str) -> None:
    """Drive a re-embed as a single atomic unit on run_with_retry. The work re-embeds the brain and
    self-marks the job 'done' in the same transaction (so it returns None — run_with_retry only
    auto-marks done for IngestResult-shaped results). Recoverable provider blips retry (re-run from
    scratch is safe — nothing committed on failure); fatal errors surface a calm message."""
    def work(session, reporter, resume):
        reembed_brain(session=session, settings=settings, llm=llm, brain_id=brain_id,
                      target_model_id=target_model_id, reporter=reporter, job_id=job_id)
        return None  # self-marked done inside the transaction

    run_with_retry(session_factory, settings, job_id, work, resumable=False, brain_id=brain_id)


# --- Register the built-in job kinds with the dispatch registry ----------------------------
# Each built-in resume handler takes the full resume_job kwargs and picks the ones it needs (so the
# registry can call every handler uniformly); externally-registered handlers do the same. Behavior for the
# built-in kinds is byte-identical to the prior hardcoded if/elif in resume_job.
def _resume_reembed(*, session_factory, settings, llm, job_id, brain_id, job_input, **_ignored) -> None:
    run_reembed_job(session_factory=session_factory, settings=settings, llm=llm,
                    job_id=job_id, brain_id=brain_id, target_model_id=job_input["embed_model_id"])


def _resume_analyze(*, session_factory, settings, storage, converter, llm, job_id, job_input,
                    **_ignored) -> None:
    resume_analyze_job(session_factory=session_factory, settings=settings, storage=storage,
                       converter=converter, llm=llm, job_id=job_id, job_input=job_input)


jobkinds.register("reembed", _resume_reembed)
jobkinds.register("analyze", _resume_analyze)
