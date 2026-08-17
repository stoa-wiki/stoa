import json
import uuid

from fastapi import (
    APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile, status,
)
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from stoa.api.deps import (
    get_converter_dep, get_llm_dep, get_session, get_session_factory_dep, get_settings_dep,
    get_storage_dep,
)
from stoa.api.schemas import (
    AwaitingReviewOut, CandidateOut, CommitRequest, IngestBatchAccepted, IngestJobAccepted,
    IngestJobOut, IngestOut, ReanalyzeRequest, StagedEntityOut, StagedPlanOut,
)
from stoa.db import session_scope
from stoa.ingest.dispatch import dispatch
from stoa.ingest.filetypes import supported_file_error
from stoa.ingest.pipeline import discard_staged, get_staged_plan
from stoa.ingest.runner import (
    resume_analyze_job, run_analyze_job, run_commit_job, run_reanalyze_job,
)
from stoa.auth.deps import current_identity, require_brain, require_job, require_source
from stoa.auth.identity import Identity
from stoa.models import IngestJob, Source

router = APIRouter()


def _join_context(shared: str, per_file: str) -> str:
    """Steering text for one file: shared batch context + the file's own description, either of
    which may be empty. Both apply; the per-file text never replaces the shared context."""
    parts = [p.strip() for p in (shared, per_file) if p and p.strip()]
    return "\n\n".join(parts)


def _staged_plan_out(source_id: uuid.UUID, plan, description: str = "", genre: str = "") -> StagedPlanOut:
    """Group the staged WritePlan by entity type, nesting each entity's claims + relations,
    so the UI can render a condensed, expandable review instead of a flat list of 35."""
    claims_by_entity: dict[str, list[str]] = {}
    for c in plan.claims:
        claims_by_entity.setdefault(c.entity_name.lower(), []).append(c.text)
    rels_by_entity: dict[str, list[str]] = {}
    for e in plan.edges:
        rels_by_entity.setdefault(e.source_name.lower(), []).append(f"{e.relation} → {e.target_name}")

    groups: dict[str, list[StagedEntityOut]] = {}
    for n in plan.nodes:
        candidates = [
            CandidateOut(node_id=str(c.node_id), name=c.name, summary=c.summary,
                         confidence=max(0, min(100, round((1.0 - c.score) * 100))))
            for c in n.candidates
        ]
        groups.setdefault(n.type or "entity", []).append(StagedEntityOut(
            name=n.name, type=n.type or "entity", summary=n.summary,
            is_new=n.existing_id is None,
            claims=claims_by_entity.get(n.name.lower(), []),
            relationships=rels_by_entity.get(n.name.lower(), []),
            candidates=candidates,
            suggested=n.suggested_existing_id is not None,
        ))
    return StagedPlanOut(
        source_id=str(source_id),
        description=description,
        genre=genre,
        new_entities=sum(1 for n in plan.nodes if n.existing_id is None),
        updated_entities=sum(1 for n in plan.nodes if n.existing_id is not None),
        total_claims=len(plan.claims),
        contradictions=sum(1 for c in plan.claims if c.contradicts_existing_id is not None),
        merges_suggested=sum(1 for n in plan.nodes if n.suggested_existing_id is not None),
        groups=groups,
    )


def _job_title(job: IngestJob) -> str:
    """The human filename for the activity row. analyze jobs carry it in job_input["filename"]
    (set at dispatch); commit/reanalyze jobs have no job_input — the frontend labels those by
    kind (or pairs them to the source via source_id), so "" is fine. Kept join-free: this runs
    in the list loop."""
    ji = job.job_input or {}
    return ji.get("filename") or ""


def _job_out(job: IngestJob) -> IngestJobOut:
    return IngestJobOut(
        job_id=str(job.id), kind=job.kind, status=job.status, stage=job.stage,
        step_i=job.step_i, step_n=job.step_n, detail=job.detail,
        source_id=str(job.source_id) if job.source_id else None,
        result=IngestOut(**job.result) if job.result else None,
        error_detail=job.error_detail,
        is_retryable=(job.status == "error" and bool((job.job_input or {}).get("raw_key"))),
        title=_job_title(job),
        review=((job.job_input or {}).get("mode") == "review"),
    )


def _create_job(session_factory, *, brain_id: uuid.UUID, kind: str,
                source_id: uuid.UUID | None = None, job_input: dict | None = None,
                max_attempts: int = 3) -> uuid.UUID:
    """Create the IngestJob in its OWN committed transaction (via the factory), not on the
    request session. The background task runs before the request session's deferred commit,
    so the row must already be committed for the task's reporter to find it."""
    with session_scope(session_factory) as s:
        job = IngestJob(brain_id=brain_id, kind=kind, status="pending", source_id=source_id,
                        job_input=job_input, max_attempts=max_attempts)
        s.add(job)
        s.flush()
        return job.id


@router.post("/brains/{brain_id}/sources", response_model=IngestBatchAccepted,
             status_code=status.HTTP_202_ACCEPTED)
def ingest_source(
    background: BackgroundTasks,
    bid: uuid.UUID = Depends(require_brain("write")),
    files: list[UploadFile] = File(...),
    descriptions: str = Form("[]"),        # JSON array aligned to files by index
    batch_context: str = Form(""),          # shared context seeding every file
    denoise: bool = Form(True),
    review: bool = Form(True),
    ident: Identity = Depends(current_identity),
    session: Session = Depends(get_session),
    session_factory=Depends(get_session_factory_dep),
    settings=Depends(get_settings_dep),
    storage=Depends(get_storage_dep),
    converter=Depends(get_converter_dep),
    llm=Depends(get_llm_dep),
) -> IngestBatchAccepted:
    """Queue 1..N files for ingestion as a SEQUENCE of background analyze jobs (1≡N — one flow).

    Each file gets its own job + checkpoint/retry and appears as a row in the activity
    panel. Per-file `descriptions[i]` (optional) steers ingestion (combined with
    `batch_context`) and is stored as the source description; blank ⇒ auto-generated by the
    DESCRIBE stage. Bytes are read synchronously here (the UploadFiles close after the response).
    """
    from stoa.ingest.pipeline import _raw_key
    try:
        desc_list = json.loads(descriptions) if descriptions else []
        if not isinstance(desc_list, list):
            raise ValueError
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="descriptions must be a JSON array")
    mode = "review" if review else "auto"
    # Attribution: stamp WHO uploaded — but ONLY a genuine authenticated uploader. In none-mode
    # (solo/local) there's no real uploader, so leave it None and let the UI degrade to "you" (no
    # attribution noise). The value-object Identity carries no row id (only subject/email/…), so we
    # resolve the persisted identities.id from ident.subject — same path authorize_brain uses. Derives
    # SOLELY from current_identity, never from a request Form field (that would be spoofable).
    added_by: str | None = None
    if ident is not None and ident.source != "none":
        from stoa.repository_auth import get_identity_by_subject
        row = get_identity_by_subject(session, ident.subject)
        added_by = str(row.id) if row is not None else None
    job_ids: list[str] = []
    for i, file in enumerate(files):
        raw = file.file.read()
        fname = file.filename or "upload"
        unsupported = supported_file_error(fname)
        if unsupported is not None:
            # Create a job already in `error` so the activity panel shows the named failure
            # (filename via job_input). No pipeline dispatch.
            err_job = _create_job(session_factory, brain_id=bid, kind="analyze",
                                  job_input={"filename": fname}, max_attempts=settings.ingest_max_attempts)
            with session_scope(session_factory) as s:
                j = s.get(IngestJob, err_job)
                j.status = "error"
                j.error_detail = unsupported
            job_ids.append(str(err_job))
            continue
        per_file = desc_list[i] if i < len(desc_list) and isinstance(desc_list[i], str) else ""
        context_note = _join_context(batch_context, per_file)
        source_id = uuid.uuid4()
        raw_key = _raw_key(bid, source_id, fname)
        storage.put(raw_key, raw)
        job_input = {"raw_key": raw_key, "source_id": str(source_id), "brain_id": str(bid),
                     "filename": fname, "context_note": context_note, "description": per_file,
                     "denoise": denoise, "mode": mode, "added_by_id": added_by}
        job_id = _create_job(session_factory, brain_id=bid, kind="analyze",
                             job_input=job_input, max_attempts=settings.ingest_max_attempts)
        # Enqueue seam: the DEFAULT runs `run` inline NOW, so add_task registers during the
        # request exactly as before (sync-under-TestClient timing preserved). An injected dispatcher
        # ignores `run` and enqueues by identity (job_id/kind), rebuilding worker-side from job_input.
        dispatch(lambda: background.add_task(
            run_analyze_job, session_factory=session_factory, settings=settings, storage=storage,
            converter=converter, llm=llm, job_id=job_id, brain_id=bid,
            filename=fname, raw_bytes=raw, context_note=context_note, description=per_file,
            denoise=denoise, mode=mode, source_id=source_id, added_by_id=added_by,
        ), job_id=job_id, kind="analyze")
        job_ids.append(str(job_id))
    return IngestBatchAccepted(job_ids=job_ids)


@router.get("/ingest-jobs/{job_id}", response_model=IngestJobOut)
def get_ingest_job(
    jid: uuid.UUID = Depends(require_job("read")),
    session: Session = Depends(get_session),
) -> IngestJobOut:
    """Poll the status/progress of a background ingest job."""
    # require_job already resolved + authorized the job (existence checked); re-fetch for the body.
    job = session.get(IngestJob, jid)
    return _job_out(job)


@router.get("/brains/{brain_id}/ingest-jobs", response_model=list[IngestJobOut])
def list_ingest_jobs(
    bid: uuid.UUID = Depends(require_brain("read")),
    limit: int = 20,
    session: Session = Depends(get_session),
) -> list[IngestJobOut]:
    """Recent ingest jobs for a brain (active + recently finished), newest first — the
    activity panel's data source."""
    jobs = session.execute(
        select(IngestJob).where(IngestJob.brain_id == bid)
        .order_by(desc(IngestJob.created_at)).limit(max(1, min(limit, 100)))
    ).scalars().all()
    return [_job_out(j) for j in jobs]


@router.post("/brains/{brain_id}/ingest-jobs/clear")
def clear_finished_jobs(bid: uuid.UUID = Depends(require_brain("write")),
                        session: Session = Depends(get_session)) -> dict:
    """Delete terminal (done OR error) jobs for a brain so the activity list stays tidy.
    Running/retrying/pending are left untouched; awaiting-review sources aren't jobs and are
    unaffected."""
    rows = session.execute(
        select(IngestJob).where(IngestJob.brain_id == bid,
                                IngestJob.status.in_(("done", "error")))
    ).scalars().all()
    for job in rows:
        session.delete(job)
    session.flush()
    return {"cleared": len(rows)}


@router.get("/brains/{brain_id}/awaiting-review", response_model=list[AwaitingReviewOut])
def list_awaiting_review(
    bid: uuid.UUID = Depends(require_brain("read")),
    session: Session = Depends(get_session),
) -> list[AwaitingReviewOut]:
    """Sources staged for review (status='review') but not yet approved/discarded — so a review
    interrupted by navigation isn't orphaned; the frontend surfaces a Resume affordance."""
    order = desc(Source.created_at) if hasattr(Source, "created_at") else Source.id
    sources = session.execute(
        select(Source).where(Source.brain_id == bid, Source.status == "review").order_by(order)
    ).scalars().all()
    return [AwaitingReviewOut(source_id=str(s.id), title=s.title,
                              created_at=s.created_at.isoformat() if getattr(s, "created_at", None) else "")
            for s in sources]


@router.post("/ingest-jobs/{job_id}/retry", response_model=IngestJobOut)
def retry_ingest_job(
    background: BackgroundTasks,
    jid: uuid.UUID = Depends(require_job("write")),
    session: Session = Depends(get_session),
    session_factory=Depends(get_session_factory_dep),
    settings=Depends(get_settings_dep),
    storage=Depends(get_storage_dep),
    converter=Depends(get_converter_dep),
    llm=Depends(get_llm_dep),
) -> IngestJobOut:
    """Manually retry a failed analyze job: reset attempts, keep the checkpoint, reschedule —
    resumes from the last good stage, no re-upload."""
    # require_job already resolved + authorized the job (existence checked); re-fetch for the body.
    job = session.get(IngestJob, jid)
    if job.status != "error":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="job is not retryable")
    if not job.job_input:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="job cannot be resumed (no saved input); please re-upload")

    # Reset + commit in the job's OWN transaction (via the factory), not on the request session.
    # The background task runs synchronously (under TestClient) BEFORE the request session's
    # deferred commit; it claims the row in a fresh transaction, so the reset must already be
    # committed (and the row's lock released) or the claim would block on the request session.
    ji = job.job_input
    with session_scope(session_factory) as s:
        job = s.get(IngestJob, jid)
        job.status = "pending"
        job.attempts = 0
        job.next_retry_at = None
        job.heartbeat_at = None
        job.error_detail = None
        s.flush()
        out = _job_out(job)   # capture the reset state for the response BEFORE the task runs

    def _resume():
        # Delegate to the shared helper (also used by the recovery sweep). It reads the raw bytes
        # INSIDE the task — so the synchronous reset response returns first — and owns the
        # KeyError → calm re-upload error path, so a missing file never strands the job.
        resume_analyze_job(session_factory=session_factory, settings=settings, storage=storage,
                           converter=converter, llm=llm, job_id=jid, job_input=ji)

    # Enqueue seam (default runs inline → add_task during the request, same timing).
    dispatch(lambda: background.add_task(_resume), job_id=jid, kind="analyze")
    return out


@router.get("/sources/{source_id}/review", response_model=StagedPlanOut)
def review_staged_source(
    sid: uuid.UUID = Depends(require_source("read")),
    session: Session = Depends(get_session),
    settings=Depends(get_settings_dep),
) -> StagedPlanOut:
    """Return the detailed, grouped staged plan for a reviewed source.

    The plan is re-resolved against the CURRENT graph on open — non-mutating —
    so the "N new entities" badge reflects reality (a sibling file may since have created an entity
    this plan still calls new), instead of the stale analyze-time verdict. The commit path re-runs
    the same resolution, so preview and commit agree."""
    try:
        plan = get_staged_plan(session=session, source_id=sid, settings=settings)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="source is not awaiting review")
    src = session.get(Source, sid)
    return _staged_plan_out(sid, plan, description=src.description if src else "",
                            genre=src.content_type if src else "")


def _require_awaiting_review(session: Session, source_id: uuid.UUID) -> Source:
    """Confirm the source exists and is staged for review (else 404), synchronously —
    so a bad commit/reanalyze request fails immediately rather than via a background job."""
    source = session.get(Source, source_id)
    if source is None or source.status != "review" or not source.staged_plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="source is not awaiting review")
    return source


@router.post("/sources/{source_id}/commit", response_model=IngestJobAccepted,
             status_code=status.HTTP_202_ACCEPTED)
def commit_reviewed_source(
    background: BackgroundTasks,
    sid: uuid.UUID = Depends(require_source("write")),
    body: CommitRequest | None = None,
    session: Session = Depends(get_session),
    session_factory=Depends(get_session_factory_dep),
    settings=Depends(get_settings_dep),
    storage=Depends(get_storage_dep),
    llm=Depends(get_llm_dep),
) -> IngestJobAccepted:
    """Approve a reviewed source: commit its staged plan (minus any excluded items) in the
    background (embeddings are slow); return a job id to poll."""
    source = _require_awaiting_review(session, sid)
    body = body or CommitRequest()
    job_id = _create_job(session_factory, brain_id=source.brain_id, kind="commit", source_id=sid)

    # Enqueue seam (default runs inline → add_task during the request, same timing).
    dispatch(lambda: background.add_task(
        run_commit_job, session_factory=session_factory, settings=settings, storage=storage,
        llm=llm, job_id=job_id, source_id=sid, exclude_entities=body.exclude_entities,
        exclude_claims=body.exclude_claims, merges=body.merges, description=body.description,
        brain_id=source.brain_id,
    ), job_id=job_id, kind="commit")
    return IngestJobAccepted(job_id=str(job_id))


@router.post("/sources/{source_id}/reanalyze", response_model=IngestJobAccepted,
             status_code=status.HTTP_202_ACCEPTED)
def reanalyze_reviewed_source(
    body: ReanalyzeRequest,
    background: BackgroundTasks,
    sid: uuid.UUID = Depends(require_source("write")),
    session: Session = Depends(get_session),
    session_factory=Depends(get_session_factory_dep),
    settings=Depends(get_settings_dep),
    llm=Depends(get_llm_dep),
) -> IngestJobAccepted:
    """Re-run analysis on a reviewed source with extra steering instructions in the
    background, re-staging the new plan; return a job id to poll. When the job completes,
    the client refetches GET /sources/{id}/review for the updated staged plan."""
    source = _require_awaiting_review(session, sid)
    job_id = _create_job(session_factory, brain_id=source.brain_id, kind="reanalyze", source_id=sid)

    # Enqueue seam (default runs inline → add_task during the request, same timing).
    dispatch(lambda: background.add_task(
        run_reanalyze_job, session_factory=session_factory, settings=settings, llm=llm,
        job_id=job_id, source_id=sid, instructions=body.instructions, brain_id=source.brain_id,
    ), job_id=job_id, kind="reanalyze")
    return IngestJobAccepted(job_id=str(job_id))


@router.post("/sources/{source_id}/discard", status_code=status.HTTP_204_NO_CONTENT)
def discard_reviewed_source(
    sid: uuid.UUID = Depends(require_source("write")),
    session: Session = Depends(get_session),
) -> None:
    """Discard a reviewed source: drop it without committing anything."""
    try:
        discard_staged(session=session, source_id=sid)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="source is not awaiting review")
