import uuid
from datetime import datetime, timezone

from sqlalchemy import update
from sqlalchemy.orm import Session

from stoa.events import record_event
from stoa.maintenance.schemas import Finding, Resolution
from stoa.models import Claim, Edge, Node, Page

# Actionable mappings; report-only kinds map to "none".
ACTION_BY_KIND: dict[str, str] = {
    "contradiction": "supersede_claim",
    "orphan_page": "delete_page",
    "duplicate_node": "merge_node",
    "dangling_link": "none",
    "stale_claim": "none",
    # A hollow entity (no claims, no edges) is surfaced as a calm "worth knowing" signal only — v1
    # never mutates it (no delete_entity path; deferred). Report-only, like stale_claim.
    "empty_entity": "none",
    # F3 — vocabulary consolidation. A duplicate_type applies as a REVERSIBLE alias-FK merge via
    # vocab.apply_type_merge (never a bespoke merge). duplicate_relation is report-only: F1 ships a
    # reversible merge only for entity types, so relation look-alikes are surfaced for awareness.
    "duplicate_type": "merge_type",
    "duplicate_relation": "none",
}


def plan_resolutions(findings: list[Finding]) -> list[Resolution]:
    """Pure: map each finding to a proposed Resolution (not yet applied)."""
    return [Resolution(finding=f, action=ACTION_BY_KIND.get(f.kind, "none")) for f in findings]


def apply_resolution(session: Session, resolution: Resolution,
                     actor_id: uuid.UUID | None = None) -> bool:
    """Apply a single resolution's mutation. Returns True if something changed.
    Runs inside the caller's transaction (no commit here).

    Every DESTRUCTIVE edit (supersede / delete_page / merge_node) first records a brain-scoped
    Event(kind="curate", actor_id=…) capturing WHO acted + a plain-English WHAT — emitted BEFORE the
    mutation so the audit row survives the deleted/merged row (human labels are read off the Finding +
    the target row first). `actor_id` is SERVER-DERIVED by the route from the authenticated identity
    (never a request/tool param — mirrors the auto_write invariant); it defaults to None so none-mode
    and every existing caller stay byte-identical (NULL actor)."""
    f = resolution.finding
    if resolution.action == "supersede_claim":
        # finding.target_id is the NEWER claim; related_id is the OLDER contradicted claim.
        old = session.get(Claim, uuid.UUID(f.related_id)) if f.related_id else None
        if old is not None and old.status == "active":
            record_event(session, brain_id=old.brain_id, kind="curate", actor_id=actor_id,
                         summary=f'Superseded claim "{f.related_label or old.text}" '
                                 f'with "{f.subject}"')
            old.status = "superseded"
            old.superseded_at = datetime.now(timezone.utc)   # BUG FIX (ingest path already does this)
            old.superseded_by = uuid.UUID(f.target_id) if f.target_id else None
            return True
        return False
    if resolution.action == "delete_page":
        page = session.get(Page, uuid.UUID(f.target_id))
        if page is not None:
            record_event(session, brain_id=page.brain_id, kind="curate", actor_id=actor_id,
                         summary=f'Deleted orphan page "{page.path}"')
            session.delete(page)
            return True
        return False
    if resolution.action == "merge_node":
        # repoint claims + edges from the dup (target_id) to the survivor (related_id), then delete dup.
        dup_id = uuid.UUID(f.target_id)
        survivor_id = uuid.UUID(f.related_id) if f.related_id else None
        if survivor_id is None:
            return False
        # Resolve the brain_id for the audit Event BEFORE we mutate/delete: use the dup's brain_id,
        # falling back to the survivor's (both live in the same brain) if the dup row is already gone.
        dup = session.get(Node, dup_id)
        brain_id = dup.brain_id if dup is not None else None
        if brain_id is None:
            survivor = session.get(Node, survivor_id)
            brain_id = survivor.brain_id if survivor is not None else None
        if brain_id is not None:  # skip the audit row only in the degenerate both-nodes-gone no-op
            record_event(session, brain_id=brain_id, kind="curate", actor_id=actor_id,
                         summary=f'Merged duplicate "{f.subject}" into "{f.related_label}"')
        session.execute(update(Claim).where(Claim.node_id == dup_id).values(node_id=survivor_id))
        session.execute(update(Edge).where(Edge.src_node_id == dup_id).values(src_node_id=survivor_id))
        session.execute(update(Edge).where(Edge.dst_node_id == dup_id).values(dst_node_id=survivor_id))
        if dup is not None:
            session.delete(dup)
        return True
    if resolution.action == "merge_type":
        # F3 — consolidate a look-alike entity type. target_id is the SOURCE (loser, the proposed
        # type); related_id is the TARGET (winner, the existing type). We ALWAYS route through the
        # reversible, ledger-backed vocab.apply_type_merge — never a bespoke merge — so `unmerge`
        # stays lossless and the raw node.type is never touched (the reversible-mapping-layer invariant
        # + the red-team lodestar). apply_type_merge re-points node.canonical_type_id, moves usage_count,
        # writes the reversal ledger, and marks the pending suggestion applied.
        from stoa.vocab import apply_type_merge, is_merge_winner
        from stoa.vocab_models import STATUS_MERGED, EntityType
        loser_id = uuid.UUID(f.target_id)
        winner_id = uuid.UUID(f.related_id) if f.related_id else None
        if winner_id is None:
            return False
        loser = session.get(EntityType, loser_id)
        # Idempotent / stale-finding guard: a gone / already-merged / chain-inducing source is a
        # graceful NO-OP — never a double-merge, a cycle, or a 500. apply_type_merge REFUSES (raises) on
        # (a) an already-merged loser and (b) a loser that is itself a merge WINNER (a CHAIN — merges are
        # FLAT); pre-checking here turns a stale Health-tab finding into a quiet no-op, mirroring
        # the merge_node idempotent guard, rather than letting the refusal surface as a 500.
        if (loser is None or loser.status == STATUS_MERGED or loser.merged_into_id is not None
                or is_merge_winner(session, loser_id)):
            return False
        # Curate Event BEFORE the mutation (human labels read off the Finding first) → the who/when/why
        # lands in the curation-activity feed exactly like supersede/delete/merge_node.
        record_event(session, brain_id=loser.brain_id, kind="curate", actor_id=actor_id,
                     summary=f'Merged type "{f.subject or loser.canonical_label}" '
                             f'into "{f.related_label}"')
        apply_type_merge(session, loser_id, winner_id, reason="maintenance consolidation")
        return True
    return False  # "none" / report-only
