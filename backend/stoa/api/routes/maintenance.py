import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from stoa.api.deps import get_llm_dep, get_session, get_storage_dep
from stoa.api.schemas import (
    AddedByOut, BrainHealthStats, CurateActivityOut, FindingOut, HistoryIntegrityOut,
    MaintenanceJobOut, MaintenanceOut, MaintenanceRequest, PruneOutcome,
)
from stoa.auth.deps import actor_identity_id, current_identity, require_curation
from stoa.auth.identity import Identity
from stoa.events import verify_chain
from stoa.maintenance.pipeline import run_lint, run_prune
from stoa.models import Claim, Event, Identity as IdentityRow, MaintenanceJob, Node, Page, Source

router = APIRouter()


def _composition_stats(session: Session, brain_id: uuid.UUID) -> BrainHealthStats:
    """Cheap brain-scoped COUNT(*)s for the Health-tab composition read. Read-only + brain-scoped
    (mirrors the detectors' brain_id filter — no cross-brain leak); one extra round of counts on a
    lint the user already initiated. `facts` counts ACTIVE claims only (superseded history is kept
    but is not a live fact)."""
    def _count(model, *conds) -> int:
        stmt = select(func.count()).select_from(model).where(model.brain_id == brain_id)
        for cond in conds:
            stmt = stmt.where(cond)
        return int(session.execute(stmt).scalar_one())

    return BrainHealthStats(
        entities=_count(Node),
        facts=_count(Claim, Claim.status == "active"),
        pages=_count(Page),
        sources=_count(Source),
    )


def _finding_out(f) -> FindingOut:
    # Carry the preview context through to the UI (related_id was previously dropped, and
    # subject/related_label are the clean human strings the plain-English before→after renders from).
    return FindingOut(kind=f.kind, target_id=f.target_id, detail=f.detail,
                      related_id=f.related_id, subject=f.subject, related_label=f.related_label)


@router.post("/brains/{brain_id}/maintenance", response_model=MaintenanceOut)
def maintenance(body: MaintenanceRequest,
                bid: uuid.UUID = Depends(require_curation()),
                ident: Identity = Depends(current_identity),
                session: Session = Depends(get_session),
                storage=Depends(get_storage_dep),
                llm=Depends(get_llm_dep)) -> MaintenanceOut:
    # OWNER-gated (require_curation): the brain owner always; a write-grantee only when the owner
    # opted the brain into curation_shared; a read-grantee never. Gates BOTH lint and prune —
    # maintenance is an owner action, even the read-only lint.
    if body.kind not in ("lint", "prune"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="kind must be lint or prune")

    # WHO ran maintenance — derived from the authenticated identity, never the request body.
    actor_id = actor_identity_id(session, ident)

    if body.kind == "lint":
        report = run_lint(session, bid, actor_id=actor_id)
        return MaintenanceOut(kind="lint",
                              findings=[_finding_out(f) for f in report.findings],
                              stats=_composition_stats(session, bid))
    # prune — per-finding go/no-go: a human reviews EVERY change. The approve callback returns True
    # only for findings in the human-approved set (keyed on the (kind, target_id) tuple), or for ALL
    # actionable findings when apply_all is the "select all" affordance. Report-only kinds
    # (stale_claim/dangling_link → action "none") are never applied regardless — run_prune's existing
    # `res.action == "none"` short-circuit owns that; the approved set only gates the actionable kinds.
    approved_keys = {(a.kind, a.target_id) for a in body.approved}

    def _approve(res) -> bool:
        if body.apply_all:
            return True
        return (res.finding.kind, res.finding.target_id) in approved_keys

    result = run_prune(session, bid, approve=_approve, actor_id=actor_id)
    if result.deleted_page_paths or result.summary()["applied"]:
        from stoa.bundle.hook import write_through_safe
        write_through_safe(session, storage, bid,
                           embedding_model_id=llm.embedding_model_id,
                           pages="all", deleted_slugs=result.deleted_slugs)
    return MaintenanceOut(kind="prune",
                          findings=[_finding_out(f) for f in result.findings],
                          applied=result.summary()["applied"], skipped=result.summary()["skipped"],
                          outcomes=[PruneOutcome(**o) for o in result.outcomes()])


@router.get("/brains/{brain_id}/maintenance/history", response_model=list[MaintenanceJobOut])
def maintenance_history(bid: uuid.UUID = Depends(require_curation()),
                        session: Session = Depends(get_session),
                        limit: int = Query(default=20, ge=1, le=100)) -> list[MaintenanceJobOut]:
    # SAME owner/curation gate as POST /maintenance (require_curation): maintenance history is the
    # brain's private activity record — a read-grantee / non-shared write-grantee / cross-owner token
    # must fail closed exactly as they do for lint/prune (re-verified in test_redteam_curation_e7).
    # Filtered on brain_id so a sibling brain's rows never leak; newest-first, capped by `limit`.
    rows = session.execute(
        select(MaintenanceJob).where(MaintenanceJob.brain_id == bid)
        .order_by(MaintenanceJob.created_at.desc()).limit(limit)
    ).scalars().all()
    return [MaintenanceJobOut(id=str(r.id), kind=r.kind, mode=r.mode, status=r.status,
                              applied_changes=r.applied_changes or {}, created_at=r.created_at,
                              findings_count=len((r.findings or {}).get("findings", [])))
            for r in rows]


def _curate_actor(actors: dict, actor_id) -> AddedByOut | None:
    """Human label for a curate Event's actor (display_name → email → short-uuid), or None for a NULL
    actor (none-mode / legacy). SAME convention as SharedByOut (brains._resolve_shared_by) — the raw
    email is exposed only because this read is owner/curation-gated, so the acting identity is
    legitimately visible to the viewer (unlike added_by, which never leaks an email to a read-grantee)."""
    if actor_id is None:
        return None
    who = actors.get(actor_id)
    if who is None:  # a since-deleted identity (actor_id is a plain UUID, not a FK) → short-uuid label
        return AddedByOut(id=str(actor_id), name=str(actor_id)[:8])
    return AddedByOut(id=str(who.id), name=(who.display_name or who.email or str(who.id)[:8]))


@router.get("/brains/{brain_id}/curation-activity", response_model=list[CurateActivityOut])
def curation_activity(bid: uuid.UUID = Depends(require_curation()),
                      session: Session = Depends(get_session),
                      limit: int = Query(default=20, ge=1, le=100)) -> list[CurateActivityOut]:
    """The brain's recent knowledge-decision (curate) records — the who/when/why of every supersede /
    merge / delete — newest-first, capped. Makes the Units A+B attribution VISIBLE in the Health tab.

    SAME owner/curation gate as POST /maintenance + the maintenance history (require_curation): a
    read-grantee / non-shared write-grantee / cross-owner / mis-scoped token fails closed IDENTICALLY
    (re-verified in test_api_curation_activity + the curation red-team). Filtered on brain_id AND
    kind="curate" so a sibling brain's rows — and non-curation Events (lint/query/ingest) — never leak.
    Display-only: reads already-visible, owner-scoped data (no new retrieval/tenancy path)."""
    # Event.ts is server_default=func.now() → IDENTICAL for every row written in ONE transaction (a
    # single prune emits several curate events at once). Order by ts alone is then nondeterministic, so
    # the capped feed could truncate a run's events arbitrarily / hide a decision. Event.id (a random
    # UUID) is a STABLE tie-break: same order every request, so truncation is deterministic.
    rows = session.execute(
        select(Event).where(Event.brain_id == bid, Event.kind == "curate")
        .order_by(Event.ts.desc(), Event.id.desc()).limit(limit)
    ).scalars().all()
    # Resolve every actor label in ONE batched lookup (no per-row query). A NULL actor stays None.
    actor_ids = {r.actor_id for r in rows if r.actor_id is not None}
    actors = {i.id: i for i in session.execute(
        select(IdentityRow).where(IdentityRow.id.in_(actor_ids))).scalars()} if actor_ids else {}
    return [CurateActivityOut(actor=_curate_actor(actors, r.actor_id), summary=r.summary, at=r.ts)
            for r in rows]


@router.get("/brains/{brain_id}/history-integrity", response_model=HistoryIntegrityOut)
def history_integrity(bid: uuid.UUID = Depends(require_curation()),
                      session: Session = Depends(get_session)) -> HistoryIntegrityOut:
    """B₁: the Health-tab tamper-evident 'history verified ✓' signal. Recomputes the brain's per-brain
    SHA-256 hash-chain over its Event log SERVER-SIDE and reports OK, or the first broken link.

    SAME owner/curation gate as /curation-activity + /maintenance (require_curation) — so the Health tab
    loads consistently for the same viewer set (owner always; a write-grantee only when the owner opted
    into curation_shared; a read-grantee / cross-owner / mis-scoped token fails closed 404/403). Purely
    read-only: recomputes hashes from already-visible, brain-scoped rows (no new retrieval/tenancy path)."""
    r = verify_chain(session, bid)
    return HistoryIntegrityOut(ok=r.ok, verified_count=r.verified_count, legacy_count=r.legacy_count,
                               total=r.total, broken_seq=r.broken_seq, reason=r.reason)
