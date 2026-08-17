from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy.orm import Session

log = logging.getLogger(__name__)

from stoa.config import Settings
from stoa.ingest.chunk import chunk_markdown
from stoa.ingest.brain_models import brain_scoped_llm
from stoa.ingest.contextualize import situate_chunks
from stoa.ingest.convert import convert_document
from stoa.ingest.denoise import denoise_markdown
from stoa.ingest.describe import describe_source
from stoa.ingest.extract import extract
from stoa.ingest.pages import render_pages
from stoa.ingest.progress import NULL_REPORTER, ProgressReporter
from stoa.ingest.locks import brain_commit_lock
from stoa.ingest.reconcile import reconcile, _match_name_or_alias, _candidates_and_suggestion
from stoa.ingest.schemas import (
    ChunkText, ExtractionResult, IngestDigest, IngestResult, ReconciledNode, WritePlan)
from stoa.ingest.stages import Stage
from stoa.log_safety import _safe_log_summary
from stoa.events import record_event
from stoa.models import Brain, Chunk, Claim, Edge, Node, Source
from stoa.providers.document import DocumentConverter
from stoa.providers.embedder import BrainEmbedder
from stoa.providers.llm import LLMProvider
from stoa.providers.models import Task
from stoa.providers.storage import StorageProvider


# Storage keys are namespaced by the source's UUID so that two uploads sharing the same
# filename don't collide/overwrite each other. The human-readable filename is retained for
# legibility; the source_id segment guarantees uniqueness and groups a source's artifacts.
def _raw_key(brain_id: uuid.UUID, source_id: uuid.UUID, filename: str) -> str:
    return f"brains/{brain_id}/raw/{source_id}/{filename}"


def _md_key(brain_id: uuid.UUID, source_id: uuid.UUID, filename: str, suffix: str) -> str:
    return f"brains/{brain_id}/markdown/{source_id}/{filename}.{suffix}.md"


def _describe_key(brain_id: uuid.UUID, source_id: uuid.UUID) -> str:
    return f"brains/{brain_id}/description/{source_id}.txt"


def _genre_key(brain_id: uuid.UUID, source_id: uuid.UUID) -> str:
    return f"brains/{brain_id}/genre/{source_id}.txt"


@dataclass
class ResumeState:
    """A job's save point handed to ingest(): which stages finished and the storage keys of
    their outputs. Stages present in `outputs` are loaded from storage instead of recomputed.
    (Stage ids are plain strings — see stoa.ingest.stages.Stage — so these sets/dicts use the
    same string keys that the checkpoint writer persists to JSONB.)"""
    completed: set[str] = field(default_factory=set)
    outputs: dict[str, str] = field(default_factory=dict)

    def has(self, stage: str) -> bool:
        return stage in self.outputs


def _extraction_key(brain_id: uuid.UUID, source_id: uuid.UUID) -> str:
    return f"brains/{brain_id}/extraction/{source_id}.json"


def _plan_key(brain_id: uuid.UUID, source_id: uuid.UUID) -> str:
    return f"brains/{brain_id}/plan/{source_id}.json"


def _contextualize_key(brain_id: uuid.UUID, source_id: uuid.UUID) -> str:
    return f"brains/{brain_id}/contextualize/{source_id}.txt"


def _via(model_id: str) -> str:
    """Progress detail suffix naming the model that ran a stage (provider-agnostic)."""
    return f"via {model_id}"


def _brain_extraction_context(session: Session, brain_id: uuid.UUID) -> tuple[str, list[str]]:
    """Brain-level extraction priors: the brain's description and the canonical names it
    already knows, so the LLM reuses existing entity names instead of fragmenting them."""
    from sqlalchemy import select as _select
    brain = session.get(Brain, brain_id)
    description = brain.description if brain else ""
    known_entities = list(session.execute(
        _select(Node.name).where(Node.brain_id == brain_id)
    ).scalars())
    return description, known_entities


def _entity_type_shortlist(session: Session, brain, llm: LLMProvider,
                           chunk_texts, source_description: str) -> list[str]:
    """Build the ingest soft-prior type shortlist for this document.
    Skips cheaply (returns []) when the brain has NO stable (seed|approved) vocabulary — a legacy/empty
    brain then gets a byte-identical no-prior prompt (no wasted embed). Otherwise embeds a bounded
    representative of the document (best-effort; a failure degrades to the usage-only shortlist, never
    breaks ingest) so the shortlist can include the types nearest THIS doc, then delegates to
    vocab.entity_type_shortlist (usage-ranked + nearest, bounded)."""
    if brain is None:
        return []
    from sqlalchemy import select as _select
    from stoa.models import EntityType
    from stoa.vocab import STATUS_APPROVED, STATUS_SEED, entity_type_shortlist
    has_stable = session.execute(
        _select(EntityType.id).where(EntityType.brain_id == brain.id)
        .where(EntityType.status.in_((STATUS_SEED, STATUS_APPROVED))).limit(1)).first()
    if not has_stable:
        return []
    query_vec = None
    try:
        rep = (source_description or "").strip() or " ".join(c.text for c in chunk_texts)[:2000]
        if rep.strip():
            query_vec = BrainEmbedder(llm, brain).embed(rep)
    except Exception:   # noqa: BLE001 — the soft prior must never break ingest; degrade to usage-only
        query_vec = None
    return entity_type_shortlist(session, brain.id, query_embedding=query_vec)


def ingest(*, session: Session, settings: Settings, storage: StorageProvider,
           converter: DocumentConverter, llm: LLMProvider,
           brain_id: uuid.UUID, filename: str, raw_bytes: bytes,
           context_note: str, description: str = "", denoise: bool = True, mode: str = "auto",
           reporter: ProgressReporter = NULL_REPORTER,
           source_id: uuid.UUID | None = None,
           added_by_id: str | uuid.UUID | None = None,
           resume: ResumeState | None = None) -> IngestResult:
    """Run the ingestion pipeline. mode='auto' commits; mode='review' stops before commit.

    `source_id` may be supplied so storage keys are stable across retries (the runner passes
    the id it persisted in job_input). `added_by_id` records WHO uploaded the source (attribution):
    an authenticated uploader's identity id, or None in none-mode/solo where there's no real uploader
    (the UI degrades to "you"). It rides in the persisted job_input so a resumed/retried ingest
    re-stamps the same uploader. `resume` carries checkpointed stage outputs; any stage in
    resume.outputs is loaded from storage instead of recomputed. A plain call (source_id=None,
    added_by_id=None, resume=None) behaves exactly as before."""
    r = resume or ResumeState()

    # Apply this brain's per-task inference overrides up front, so every LLM stage below
    # (DESCRIBE/DENOISE/EXTRACT/RECONCILE and the _commit it forwards `llm` to) runs the
    # brain's chosen models. No-override brains get the same provider back (transparent).
    _brain = session.get(Brain, brain_id)
    if _brain is not None:
        llm = brain_scoped_llm(llm, _brain)

    # 1. store raw (immutable) + create source row. The source id is reused when supplied
    # (stable storage keys across retries) and otherwise generated up front so the storage
    # key can be namespaced by it (unique per upload, even for duplicate filenames).
    reporter.stage(Stage.STORE_RAW)
    source_id = source_id or uuid.uuid4()
    raw_uri = storage.put(_raw_key(brain_id, source_id, filename), raw_bytes)
    source = Source(id=source_id, brain_id=brain_id, title=filename, context_note=context_note,
                    storage_uri=raw_uri, content_type="", denoise_enabled=denoise,
                    added_by_id=(uuid.UUID(str(added_by_id)) if added_by_id else None),
                    status="processing")
    session.add(source)
    session.flush()
    reporter.checkpoint(Stage.STORE_RAW)

    # 2. convert (load if checkpointed)
    reporter.stage(Stage.CONVERT, "MarkItDown")
    conv_key = _md_key(brain_id, source_id, filename, "converted")
    if r.has(Stage.CONVERT):
        markdown = storage.get(r.outputs[Stage.CONVERT]).decode()
    else:
        markdown = convert_document(converter, raw_bytes, filename)
        source.converted_md_uri = storage.put(conv_key, markdown.encode())
    reporter.checkpoint(Stage.CONVERT, conv_key)

    # 2b. describe (load if checkpointed). User-provided text is stored verbatim (no LLM);
    # blank text is auto-summarized from the converted markdown + the brain's known entities.
    reporter.stage(Stage.DESCRIBE, _via(llm.for_task(Task.DESCRIBE).inference_model_id))
    desc_key = _describe_key(brain_id, source_id)
    if r.has(Stage.DESCRIBE):
        source.description = storage.get(r.outputs[Stage.DESCRIBE]).decode()
        # The original Source row was rolled back with the failed attempt, so the genre isn't on
        # the DB row — restore it from its own checkpoint key. Fall back to the free structural
        # sniff (markdown is already reloaded by now) for older checkpoints that lack the key.
        from stoa.ingest.genre import sniff_genre, Genre
        try:
            source.content_type = storage.get(_genre_key(brain_id, source_id)).decode()
        except KeyError:
            source.content_type = sniff_genre(markdown, filename) or Genre.OTHER.value
    elif description.strip():
        source.description = description.strip()
        # No LLM on the user-provided path: derive genre from the free structural sniff.
        from stoa.ingest.genre import sniff_genre, Genre
        source.content_type = sniff_genre(markdown, filename) or Genre.OTHER.value
    else:
        brain_description, known_entities = _brain_extraction_context(session, brain_id)
        described = describe_source(
            llm.for_task(Task.DESCRIBE), markdown, brain_description=brain_description,
            known_entities=known_entities,
            filename=filename, max_chars=settings.ingest_describe_max_chars)
        source.description = described.description
        source.content_type = described.genre
    if not r.has(Stage.DESCRIBE):
        storage.put(desc_key, source.description.encode())
        storage.put(_genre_key(brain_id, source_id), (source.content_type or "").encode())
    reporter.checkpoint(Stage.DESCRIBE, desc_key)

    # 3. denoise (optional; load if checkpointed)
    if denoise:
        reporter.stage(Stage.DENOISE, _via(llm.for_task(Task.DESCRIBE).inference_model_id))
        den_key = _md_key(brain_id, source_id, filename, "denoised")
        if r.has(Stage.DENOISE):
            markdown = storage.get(r.outputs[Stage.DENOISE]).decode()
        else:
            markdown = denoise_markdown(llm.for_task(Task.DESCRIBE), markdown, context_note)
            source.denoised_md_uri = storage.put(den_key, markdown.encode())
        reporter.checkpoint(Stage.DENOISE, den_key)

    # 4. chunk (pure function of markdown — cheap, always recompute). The chunk-sizing params
    # and the brain's pinned embedder id are threaded in so an offline bundle rebuild
    # (importer) re-derives identical chunks (chunks are a derived cache; the bundle stores
    # markdown, not chunks). Both call sites MUST pass identical params.
    reporter.stage(Stage.CHUNK)
    _embed_model_id = (_brain.embed_model_id if _brain else "") or llm.embedding_model_id
    chunk_texts = chunk_markdown(markdown, target_tokens=settings.chunk_target_tokens,
                                 overlap_tokens=settings.chunk_overlap_tokens,
                                 model_id=_embed_model_id)

    # 4b. contextualize (load if checkpointed; disabled path still emits stage marker)
    # The contextual_retrieval flag gates ONLY the expensive LLM blurb (layer 3). The cheap
    # deterministic layers (doc title, section breadcrumb, doc description) are always-on and
    # applied unconditionally at _commit time via build_context_block(blurb="").
    if r.has(Stage.CONTEXTUALIZE):
        # Resume: load previously-stored blurbs and assign to chunk_texts
        raw_blurbs = storage.get(r.outputs[Stage.CONTEXTUALIZE]).decode().split("\n")
        if len(raw_blurbs) == len(chunk_texts):
            for ct, blurb in zip(chunk_texts, raw_blurbs):
                ct.context = blurb
        else:
            # Defensive: counts mismatch (shouldn't happen, but don't crash the resume)
            log.warning(
                "CONTEXTUALIZE checkpoint blurb count %d != chunk count %d for source %s; "
                "falling back to empty contexts", len(raw_blurbs), len(chunk_texts), source_id)
        reporter.stage(Stage.CONTEXTUALIZE, "loaded from checkpoint")
        reporter.checkpoint(Stage.CONTEXTUALIZE, r.outputs[Stage.CONTEXTUALIZE])
    elif settings.contextual_retrieval:
        reporter.stage(Stage.CONTEXTUALIZE, _via(llm.for_task(Task.CONTEXTUALIZE).inference_model_id))
        blurbs = situate_chunks(llm.for_task(Task.CONTEXTUALIZE), document=markdown, chunks=chunk_texts)
        for ct, blurb in zip(chunk_texts, blurbs):
            ct.context = blurb
        # Degradation signal: if this is a multi-chunk doc and every blurb is empty, the
        # provider failed silently on all chunks — make the outage LOUD (but don't fail).
        if len(chunk_texts) > 1 and not any(blurbs):
            log.warning(
                "CONTEXTUALIZE degraded for source %s: all %d blurbs are empty — "
                "a systemic provider issue is likely; falling back to deterministic context layers",
                source_id, len(chunk_texts))
            reporter.stage(Stage.CONTEXTUALIZE,
                           "degraded — no blurbs generated (systemic provider issue)")
        # Persist blurbs (one per line; replace internal newlines so line-split round-trips)
        ctx_key = _contextualize_key(brain_id, source_id)
        storage.put(ctx_key, "\n".join(b.replace("\n", " ") for b in blurbs).encode())
        reporter.checkpoint(Stage.CONTEXTUALIZE, ctx_key)
    else:
        # Disabled: emit the stage marker (frontend checklist honesty) but do no LLM work.
        # Deterministic context layers (title/section/description) still apply at _commit time.
        reporter.stage(Stage.CONTEXTUALIZE, "skipped (contextual retrieval disabled)")

    # 5. extract (load if checkpointed — expensive LLM stage)
    reporter.stage(Stage.EXTRACT, _via(llm.for_task(Task.EXTRACT).inference_model_id))
    if r.has(Stage.EXTRACT):
        extraction = ExtractionResult.model_validate_json(storage.get(r.outputs[Stage.EXTRACT]))
    else:
        brain_description, known_entities = _brain_extraction_context(session, brain_id)
        # Content-aware ingestion is gated here: when off, send EMPTY guidance so the
        # extraction prompt is byte-identical to the no-guidance prompt (the eval off-arm + operator
        # off-switch). The genre is still PERSISTED on the source above (DESCRIBE stage) regardless,
        # so benchmarks have the column populated even in an off-arm.
        _ca = settings.content_aware_extraction
        # F2 soft prior: reuse-pressure toward the brain's existing types, always-on and
        # independent of the content-aware genre gate (native from day one). Empty for an empty vocab.
        # `extraction_type_prior` (default on) gates it OFF for the exit-gate no-harm A/B — an empty
        # shortlist makes the EXTRACT prompt byte-identical to the no-prior prompt (isolates the type-prior's recall effect).
        type_shortlist = (_entity_type_shortlist(session, _brain, llm, chunk_texts, source.description)
                          if settings.extraction_type_prior else [])
        extraction = extract(llm.for_task(Task.EXTRACT), chunk_texts, context_note,
                             brain_description=brain_description, known_entities=known_entities,
                             source_description=(source.description if _ca else ""),
                             genre=(source.content_type if _ca else ""),
                             type_shortlist=type_shortlist,
                             extraction_span=settings.extraction_span,
                             extraction_valid_time=settings.extraction_valid_time)
        storage.put(_extraction_key(brain_id, source_id), extraction.model_dump_json().encode())
    reporter.checkpoint(Stage.EXTRACT, _extraction_key(brain_id, source_id))

    # 6. reconcile (load if checkpointed). Fuzzy vector merge candidates are computed only in
    # review mode (auto-ingest merges on exact name/alias only — fuzzy merges always require
    # human review).
    reporter.stage(Stage.RECONCILE, _via(llm.for_task(Task.RECONCILE).inference_model_id))
    if r.has(Stage.RECONCILE):
        plan = WritePlan.model_validate_json(storage.get(r.outputs[Stage.RECONCILE]))
    else:
        plan = reconcile(session, brain_id, extraction, llm.for_task(Task.RECONCILE),
                         settings=settings,
                         compute_candidates=(mode == "review"), reporter=reporter)
        storage.put(_plan_key(brain_id, source_id), plan.model_dump_json().encode())
    reporter.checkpoint(Stage.RECONCILE, _plan_key(brain_id, source_id))

    # 7. render pages (pure function of plan — cheap, always recompute)
    reporter.stage(Stage.RENDER_PAGES)
    page_drafts = render_pages(plan)

    if mode == "review":
        # Stage the proposed plan + chunk texts on the source so the user can Approve
        # (commit_staged) or Discard (discard_staged). Nothing is written to the graph yet.
        reporter.stage(Stage.STAGING)
        source.status = "review"
        source.staged_plan = {
            "plan": plan.model_dump(mode="json"),
            "chunks": [c.model_dump() for c in chunk_texts],
        }
        digest = _digest(plan, pages_written=len(page_drafts))
        session.flush()
        return IngestResult(source_id=source.id, digest=digest, committed=False,
                            write_plan=plan)

    # 8 + 9. commit in one transaction (caller's session; session_scope/commit owns the txn)
    pages_written, touched, merged = _commit(session, settings, llm, brain_id, source, chunk_texts,
                                             plan, page_drafts, reporter=reporter)
    digest = _digest(plan, pages_written=pages_written, merged_from_siblings=merged)
    return IngestResult(source_id=source.id, digest=digest, committed=True, write_plan=plan,
                        touched_node_ids=touched)


def _require_staged(session: Session, source_id: uuid.UUID) -> Source:
    source = session.get(Source, source_id)
    if source is None or source.status != "review" or not source.staged_plan:
        raise ValueError("source is not awaiting review")
    return source


def refresh_preview(session: Session, brain_id: uuid.UUID, plan: WritePlan, *,
                    settings: Settings) -> WritePlan:
    """Part C — a PURE, NON-MUTATING re-resolution of a frozen staged plan against the
    CURRENT graph, for the review preview ONLY. The frozen extraction froze each node's is-new/
    update verdict at ANALYZE time; a sibling file (or a concurrent writer) may since have created
    or aliased an entity the plan still calls "new", so the "N new entities" badge would LIE. This
    recomputes, per node, the exact name/alias match against the live graph NOW (zero LLM) and
    refreshes fuzzy candidates by REUSING the frozen embedding (zero LLM) — returning a FRESH
    WritePlan for display. It writes NOTHING (never touches source.staged_plan): the frozen
    extraction stays the source of truth and the Part-B commit re-resolve is authoritative, so
    preview and commit agree. Deep-copies each node so the input plan is left untouched."""
    refreshed: list[ReconciledNode] = []
    for rn in plan.nodes:
        node = rn.model_copy(deep=True)
        live = _match_name_or_alias(session, brain_id, node.name)
        if live is not None:
            # Now an exact/alias hit → show as an update; an exact hit clears fuzzy suggestions
            # (mirrors reconcile: exact/alias match short-circuits vector work).
            node.existing_id = live.id
            node.candidates = []
            node.suggested_existing_id = None
        else:
            # Still new: refresh candidates against the live graph using the FROZEN embedding
            # (no re-embed). Auto-mode plans carry no frozen vector → leave candidates as-is.
            node.existing_id = None
            if node.embedding is not None:
                node.candidates, node.suggested_existing_id = _candidates_and_suggestion(
                    session, brain_id, node.embedding, settings)
        refreshed.append(node)
    return WritePlan(nodes=refreshed, edges=list(plan.edges), claims=list(plan.claims))


def get_staged_plan(*, session: Session, source_id: uuid.UUID,
                    settings: Settings | None = None) -> WritePlan:
    """Return the staged WritePlan for a review-mode source (read-only). When `settings` is
    supplied, the plan is re-resolved against the CURRENT graph for an honest live preview (Part
    C) — non-mutating: source.staged_plan is unchanged. Without settings, returns the raw frozen
    plan (back-compat)."""
    source = _require_staged(session, source_id)
    plan = WritePlan.model_validate(source.staged_plan["plan"])
    if settings is not None:
        plan = refresh_preview(session, source.brain_id, plan, settings=settings)
    return plan


def _filter_plan(plan: WritePlan, exclude_entities: set[str],
                 exclude_claims: set[str]) -> WritePlan:
    """Drop excluded entities (by name) and claims (by text). Edges touching an excluded
    entity are also dropped; claims about an excluded entity are dropped too."""
    ex_e = {n.lower() for n in exclude_entities}
    ex_c = set(exclude_claims)
    nodes = [n for n in plan.nodes if n.name.lower() not in ex_e]
    kept_names = {n.name.lower() for n in nodes}
    edges = [e for e in plan.edges
             if e.source_name.lower() in kept_names and e.target_name.lower() in kept_names]
    claims = [c for c in plan.claims
              if c.entity_name.lower() in kept_names and c.text not in ex_c]
    return WritePlan(nodes=nodes, edges=edges, claims=claims)


def commit_staged(*, session: Session, settings: Settings, llm: LLMProvider,
                  source_id: uuid.UUID, exclude_entities: list[str] | None = None,
                  exclude_claims: list[str] | None = None,
                  merges: dict[str, str] | None = None,
                  description: str | None = None,
                  reporter: ProgressReporter = NULL_REPORTER) -> IngestResult:
    """Approve a staged (review-mode) source: commit its staged plan to the graph,
    optionally excluding specific entities (by name) and claims (by text).

    `merges` maps an extracted entity's display name → an existing target node id (string):
    a user-confirmed fuzzy merge. The entity's claims/edges/page attach to the target and the
    variant name is learned into the target's aliases so the next document is an exact hit."""
    reporter.stage(Stage.LOAD_STAGED)
    source = _require_staged(session, source_id)
    _brain = session.get(Brain, source.brain_id)
    if _brain is not None:
        llm = brain_scoped_llm(llm, _brain)
    if description is not None:
        source.description = description.strip()
    plan = WritePlan.model_validate(source.staged_plan["plan"])
    if exclude_entities or exclude_claims:
        plan = _filter_plan(plan, set(exclude_entities or []), set(exclude_claims or []))
    chunk_texts = [ChunkText.model_validate(c) for c in source.staged_plan["chunks"]]
    page_drafts = render_pages(plan)
    pages_written, touched, merged = _commit(session, settings, llm, source.brain_id, source,
                                             chunk_texts, plan, page_drafts, reporter=reporter,
                                             merges=merges or {})
    source.staged_plan = None  # clear the staging payload now that it's committed
    digest = _digest(plan, pages_written=pages_written, merged_from_siblings=merged)
    session.flush()
    return IngestResult(source_id=source.id, digest=digest, committed=True, write_plan=plan,
                        touched_node_ids=touched)


def reanalyze_staged(*, session: Session, settings: Settings, llm: LLMProvider,
                     source_id: uuid.UUID, instructions: str,
                     reporter: ProgressReporter = NULL_REPORTER) -> IngestResult:
    """Re-run extraction + reconciliation on the staged chunks with extra steering
    instructions (e.g. 'merge GBX and Globex'), and re-stage the new plan."""
    source = _require_staged(session, source_id)
    _brain = session.get(Brain, source.brain_id)
    if _brain is not None:
        llm = brain_scoped_llm(llm, _brain)
    chunk_texts = [ChunkText.model_validate(c) for c in source.staged_plan["chunks"]]
    reporter.stage(Stage.EXTRACT, _via(llm.for_task(Task.EXTRACT).inference_model_id))
    brain_description, known_entities = _brain_extraction_context(session, source.brain_id)
    # Content-aware ingestion gated as in ingest(): off → empty guidance (byte-identical
    # no-guidance prompt); the genre stays on the source row, only the guidance into extract is gated.
    _ca = settings.content_aware_extraction
    type_shortlist = (_entity_type_shortlist(session, _brain, llm, chunk_texts, source.description)
                      if settings.extraction_type_prior else [])
    extraction = extract(llm.for_task(Task.EXTRACT), chunk_texts,
                         _steered_note(source.context_note, instructions),
                         brain_description=brain_description, known_entities=known_entities,
                         source_description=(source.description if _ca else ""),
                         genre=(source.content_type if _ca else ""),
                         type_shortlist=type_shortlist,
                         extraction_span=settings.extraction_span,
                         extraction_valid_time=settings.extraction_valid_time)
    reporter.stage(Stage.RECONCILE, _via(llm.for_task(Task.RECONCILE).inference_model_id))
    plan = reconcile(session, source.brain_id, extraction, llm.for_task(Task.RECONCILE),
                     settings=settings,
                     compute_candidates=True, reporter=reporter)
    reporter.stage(Stage.RENDER_PAGES)
    page_drafts = render_pages(plan)
    reporter.stage(Stage.STAGING)
    source.staged_plan = {
        "plan": plan.model_dump(mode="json"),
        "chunks": [c.model_dump() for c in chunk_texts],
    }
    digest = _digest(plan, pages_written=len(page_drafts))
    session.flush()
    return IngestResult(source_id=source.id, digest=digest, committed=False, write_plan=plan)


def _steered_note(context_note: str, instructions: str) -> str:
    if not instructions.strip():
        return context_note
    return f"{context_note}\n\nADDITIONAL INSTRUCTIONS FROM THE USER (follow these): {instructions.strip()}"


def discard_staged(*, session: Session, source_id: uuid.UUID) -> None:
    """Discard a staged (review-mode) source: drop the source row, committing nothing.
    The immutable raw file in storage is left as-is (cheap, and re-uploadable)."""
    source = session.get(Source, source_id)
    if source is None or source.status != "review":
        raise ValueError("source is not awaiting review")
    session.delete(source)
    session.flush()


def _digest(plan: WritePlan, pages_written: int, merged_from_siblings: int = 0) -> IngestDigest:
    # new/updated here reflect the PLAN's analyze-time resolution (what the review preview shows).
    # `merged_from_siblings` (Part E) is the commit-time correction: how many plan-"new" nodes were
    # silently merged into a node a sibling created first — 0 on the staging/preview digests, set
    # only on the committed digests where the re-resolve actually ran.
    new_entities = sum(1 for n in plan.nodes if n.existing_id is None)
    updated = sum(1 for n in plan.nodes if n.existing_id is not None)
    contradictions = sum(1 for c in plan.claims if c.contradicts_existing_id is not None)
    return IngestDigest(new_entities=new_entities, updated_entities=updated,
                        new_claims=len(plan.claims), contradictions=contradictions,
                        pages_written=pages_written, merged_from_siblings=merged_from_siblings)


def _learn_alias(target: Node, variant_name: str) -> None:
    """Record a confirmed merge variant on the target node as a lowercased alias, so the next
    document referring to it is an exact hit. Reassigns the list so SQLAlchemy marks it dirty."""
    alias = variant_name.lower()
    current = list(target.aliases or [])
    if alias != target.name.lower() and alias not in current:
        target.aliases = current + [alias]


def _commit(session: Session, settings: Settings, llm: LLMProvider, brain_id: uuid.UUID,
            source: Source, chunk_texts, plan: WritePlan, page_drafts,
            reporter: ProgressReporter = NULL_REPORTER,
            merges: dict[str, str] | None = None) -> tuple[int, list[str], int]:
    # Part D — per-brain commit serialization. Take the transaction-scoped advisory lock
    # BEFORE any read or write below, so concurrent commits into ONE brain (MCP threads / a durable
    # queue) serialize: the second blocks here until the first COMMITs, then re-resolves (Part B)
    # against the now-committed state instead of duplicating. Uncontended (≈free) on the sequential
    # self-host path. The lock is keyed on an integer, not a table row, so it's PRIVILEGE-FREE (needs no
    # grant — load-bearing for a restricted `stoa_app` role), XACT-SCOPED (auto-releases at
    # COMMIT/ROLLBACK, no pool leak), and RLS-ORTHOGONAL. Every property is proven against a live
    # pg17 in tests/test_advisory_lock_probe.py (the C0 gate). No-ops on non-postgresql binds.
    brain_commit_lock(session, brain_id)
    brain = session.get(Brain, brain_id)
    embed_llm = BrainEmbedder(llm, brain)
    embed_via = _via(embed_llm.model_id)
    reporter.stage(Stage.EMBED, embed_via)
    # User-confirmed fuzzy merges: entity display-name → target node id. A merged entity
    # reuses the target node and learns its variant name as a (lowercased) alias.
    merges = merges or {}
    # nodes: upsert by name (create new, reuse existing_id, or merge into a confirmed target)
    node_id_by_name: dict[str, uuid.UUID] = {}
    # Part E: names the plan called NEW but that the commit-time re-resolve (Part B)
    # silently merged into a node a sibling/concurrent writer created first — surfaced in the digest.
    silently_merged: list[str] = []
    for i, rn in enumerate(plan.nodes, 1):
        reporter.step(i, len(plan.nodes), f"embedding entities {i}/{len(plan.nodes)} · {embed_via}")
        merge_target = merges.get(rn.name)
        if merge_target is not None:
            target = session.get(Node, uuid.UUID(merge_target))
            if target is not None:
                node_id_by_name[rn.name] = target.id
                _learn_alias(target, rn.name)
                if rn.summary and not target.summary:
                    target.summary = rn.summary
                continue
            # target vanished (rare) — fall through to create the node instead of losing it
        if rn.existing_id is not None:
            node_id_by_name[rn.name] = rn.existing_id
            if rn.summary:
                existing = session.get(Node, rn.existing_id)
                if existing and not existing.summary:
                    existing.summary = rn.summary
        else:
            # Part B — the deterministic re-resolve that kills the bulk-load duplicate.
            # The plan marked this node NEW against the graph as it was at ANALYZE time (G0). Since
            # then a sibling file in the same bulk upload — or a concurrent writer (MCP thread /
            # a durable queue) — may have created this very entity. Re-run the exact name/alias match
            # against the LIVE graph NOW (zero LLM): a HIT merges into that node instead of creating
            # a duplicate; a MISS creates as before. Runs on EVERY commit path (auto ingest() and
            # commit_staged), so it fixes the review-mode file-by-file bug AND the concurrent path.
            live = _match_name_or_alias(session, brain_id, rn.name)
            if live is not None:
                node_id_by_name[rn.name] = live.id
                if rn.summary and not live.summary:   # copy summary if the sibling has none
                    live.summary = rn.summary
                silently_merged.append(rn.name)       # Part E: record the silent dedup
                continue
            # Genuinely new: reuse the FROZEN analyze-time embedding when present (review mode, Part
            # A), else embed at write time (auto mode — byte-identical because embeddings are
            # deterministic for a fixed model+text). Reusing the frozen vector is only valid because
            # name/summary are IMMUTABLE through review — nothing between analyze and commit edits
            # them. If summary-editing is ever added to the review UI, this reused vector would go
            # stale (it embeds the analyze-time text); revisit this reuse then. The fallback embeds
            # the SAME stripped `(name + " " + summary)` text reconcile froze, so both paths agree.
            emb = (rn.embedding if rn.embedding is not None
                   else embed_llm.embed((rn.name + " " + rn.summary).strip()))
            node = Node(brain_id=brain_id, type=rn.type, name=rn.name, summary=rn.summary,
                        embedding=emb)
            session.add(node); session.flush()
            node_id_by_name[rn.name] = node.id

    # Canonicalize each committed node's raw TYPE onto the brain's self-building
    # vocabulary, stamping node.canonical_type_id. This is a REVERSIBLE MAPPING layer: the raw node.type
    # is NEVER overwritten (a merge later just re-points this FK). It runs on the normal commit path, so
    # it fires for BOTH auto-ingest and review→approve — types ride along INVISIBLY; the user never
    # reviews types separately (the NO-OVERLOAD principle). Types are canonicalized FIRST so the
    # relation pass below can use each edge's endpoint canonical types as the domain/range disambiguation
    # signal. Embeddings are computed per DISTINCT raw label (cached) via the brain's embedder
    # so the vocab's pgvector band-match sees the label in the SAME space as the seed embeddings; the
    # deterministic normalization-twin fold (the only auto-merge) needs no vector at all.
    from stoa.vocab import canonicalize_entity_type, canonicalize_relation_type
    # Per-embedder auto-calibration: thread THIS brain's calibrated merge-suggestion floor (suggest_sim)
    # AND high-confidence auto-alias band (high_sim) into canonicalization, each falling back to the
    # global Settings / vocab module constant when the brain has no calibration record (NULL-safe →
    # byte-identical for existing brains + the default Titan user). Cosine scale is per-embedder, so a
    # fixed Titan-tuned 0.18/0.92 would misfire on another embedder (e.g. bge-small runs "hot").
    from stoa.calibration import resolve_brain_thresholds
    _suggest_sim, _high_sim, _, _ = resolve_brain_thresholds(brain, settings)
    canon_type_by_node: dict[uuid.UUID, uuid.UUID | None] = {}
    _type_vec_cache: dict[str, list[float] | None] = {}
    for node_id in dict.fromkeys(node_id_by_name.values()):   # distinct ids, stable order
        node = session.get(Node, node_id)
        if node is None:
            continue
        raw_type = node.type or "entity"
        if raw_type not in _type_vec_cache:
            _type_vec_cache[raw_type] = embed_llm.embed(raw_type)
        res = canonicalize_entity_type(session, brain_id, raw_type,
                                       embedding_or_text=_type_vec_cache[raw_type],
                                       suggest_sim=_suggest_sim, high_sim=_high_sim,
                                       tenant_id=brain.tenant_id if brain else None)
        node.canonical_type_id = res.type_id
        canon_type_by_node[node_id] = res.type_id

    # edges (dedupe: skip if an identical src/dst/relation edge already exists). A NEW edge gets its
    # relation canonicalized with the endpoints' canonical types as domain/range; an existing
    # (deduped) edge keeps the canonical_relation_id it was stamped with when first written.
    from sqlalchemy import select as _select
    _rel_vec_cache: dict[str, list[float] | None] = {}
    for e in plan.edges:
        src_id = node_id_by_name.get(e.source_name)
        dst_id = node_id_by_name.get(e.target_name)
        if not (src_id and dst_id):
            continue
        exists = session.execute(
            _select(Edge.id).where(Edge.brain_id == brain_id)
            .where(Edge.src_node_id == src_id).where(Edge.dst_node_id == dst_id)
            .where(Edge.relation == e.relation)
        ).first()
        if exists is None:
            if e.relation not in _rel_vec_cache:
                _rel_vec_cache[e.relation] = embed_llm.embed(e.relation)
            dom = canon_type_by_node.get(src_id)
            rng = canon_type_by_node.get(dst_id)
            rel_res = canonicalize_relation_type(
                session, brain_id, e.relation, embedding_or_text=_rel_vec_cache[e.relation],
                suggest_sim=_suggest_sim, high_sim=_high_sim,
                domain_type_ids=[dom] if dom else None, range_type_ids=[rng] if rng else None,
                tenant_id=brain.tenant_id if brain else None)
            session.add(Edge(brain_id=brain_id, src_node_id=src_id, dst_node_id=dst_id,
                             relation=e.relation, source_id=source.id,
                             canonical_relation_id=rel_res.type_id))

    # chunks + embeddings: assemble contextual embed_text from deterministic layers +
    # optional LLM blurb, then embed that (not the clean text). The clean text is stored
    # separately so retrieval returns the original content, not the augmented embedding string.
    # Chunks are written BEFORE claims so each claim can bind its faithfulness
    # span to the real chunk row (chunk_id FK) it was located in — chunk_by_ordinal maps the chunk's
    # ordinal to its (post-flush) row so the claim loop below resolves chunk_id.
    from stoa.ingest.contextualize import build_context_block, build_embed_text
    doc_title = source.title or ""
    doc_description = source.description or ""
    chunk_by_ordinal: dict[int, Chunk] = {}
    for i, ct in enumerate(chunk_texts, 1):
        reporter.step(i, len(chunk_texts), f"embedding chunks {i}/{len(chunk_texts)} · {embed_via}")
        context_block = build_context_block(
            doc_title=doc_title, section=ct.section, doc_description=doc_description,
            blurb=ct.context or "")
        embed_text = build_embed_text(context_block=context_block, text=ct.text)
        chunk = Chunk(brain_id=brain_id, source_id=source.id, text=ct.text,
                      ordinal=ct.ordinal,
                      context=(ct.context or None),
                      embed_text=embed_text,
                      embedding=embed_llm.embed(embed_text))
        session.add(chunk)
        chunk_by_ordinal[ct.ordinal] = chunk
    session.flush()  # populate chunk ids so each claim can bind its faithfulness span (chunk_id FK)

    # claims (+ supersede contradicted). The DETERMINISTIC faithfulness gate (the
    # hallucination detector, NEVER an LLM self-judge) — locate each claim's verbatim source_quote in
    # its source chunk (exact → fuzzy-containing-sentence → flag). Located → stamp chunk_id + the span
    # offsets + source_verified=True; unlocatable → source_verified=False (a likely fabrication),
    # committed WITH the flag (surfaced in review, never silently dropped/trusted). No quote (span off
    # / legacy) → nothing to verify → source_verified stays True.
    # The valid-time refinement of the CONTRADICTS consequence (per the decision
    # table) lives HERE, at the supersede path — reconcile.py still only DETECTS. When the LLM flagged a
    # contradiction, `decide_validity` compares the new claim's parsed validity against the existing
    # claim's stored validity and returns coexist / truncate / supersede. GRACEFUL DEGRADATION: with no
    # dates on either side (the vast majority), it returns action="supersede" → BYTE-IDENTICAL to the
    # base supersede below. Only a CONTRADICTS with BOTH sides carrying explicit disjoint dates changes
    # behavior (coexist/truncate) — safe by construction.
    from stoa.ingest.faithfulness import locate_quote
    from stoa.ingest.valid_time import decide as decide_validity
    for c in plan.claims:
        node_id = node_id_by_name.get(c.entity_name)
        if not node_id:
            continue
        quote = getattr(c, "source_quote", "") or ""
        chunk_id = quote_start = quote_end = None
        source_verified = True
        if quote.strip():
            loc = locate_quote(quote, chunk_texts)
            source_verified = loc.verified
            if loc.verified and loc.ordinal in chunk_by_ordinal:
                chunk_id = chunk_by_ordinal[loc.ordinal].id
                quote_start, quote_end = loc.start, loc.end
        # Resolve the CONTRADICTS consequence before creating the claim, so `contradicts` is set ONLY
        # when we actually supersede (a coexist/truncate is NOT a supersession — both claims stay active).
        vf, vt, vp = c.valid_from, c.valid_to, c.valid_precision
        old = None
        decision = None
        contradicts = None
        if c.contradicts_existing_id is not None:
            old = session.get(Claim, c.contradicts_existing_id)
            if old is None:
                # The contradicted claim vanished (rare) — preserve today's behavior: record the
                # (now-dangling, ON DELETE SET NULL) link, supersede nothing.
                contradicts = c.contradicts_existing_id
            else:
                decision = decide_validity((vf, vt, vp),
                                           (old.valid_from, old.valid_to, old.valid_precision))
                if decision.action == "supersede":
                    contradicts = old.id
        new_claim = Claim(brain_id=brain_id, node_id=node_id, text=c.text,
                          source_id=source.id, status="active",
                          contradicts=contradicts,
                          chunk_id=chunk_id, source_quote=(quote or None),
                          quote_start=quote_start, quote_end=quote_end,
                          source_verified=source_verified,
                          valid_from=vf, valid_to=vt, valid_precision=vp)
        session.add(new_claim)
        if decision is not None and decision.action == "supersede":
            # Supersede (today's behavior). decision.conflict marks a GENUINE same-window conflict (vs
            # the plain "can't prove disjointness" / undated degradation supersede) — surfaced for review
            # via the EXISTING superseded-claim maintenance/history surface (no schema change; a richer
            # "review flag" affordance is the C-frontend follow-up).
            old.status = "superseded"
            old.superseded_at = datetime.now(timezone.utc)
            # Claim.id (default=_uid) only populates at flush — flush the new claim before reading
            # its id so the older claim links forward to the one that replaced it (parity with the
            # maintenance supersede path).
            session.flush()
            old.superseded_by = new_claim.id
        elif decision is not None and decision.action == "truncate":
            # Coexist + close the EARLIER open-ended claim's open end to the LATER's start (Graphiti's
            # t_invalid := t_valid). Set an EXACT boundary (precision "datetime") so end-expansion can't
            # re-introduce the overlap. Both claims stay active.
            if decision.truncate_target == "existing":
                old.valid_to = decision.truncate_to
                old.valid_precision = "datetime"
            else:  # "new"
                new_claim.valid_to = decision.truncate_to
                new_claim.valid_precision = "datetime"
        # action == "coexist" (or no contradiction) → both claims stay active, nothing to retire.

    # flush so the just-written nodes/edges/claims are queryable for page regeneration
    session.flush()

    # pages: regenerate each touched entity's page from its FULL accumulated graph state,
    # and upsert by path so re-ingest refreshes the page instead of duplicating it.
    from stoa.ingest.pages import extract_wikilink_slugs, render_entity_page_from_db, slugify
    from stoa.repository import rebuild_page_links, upsert_page
    upserted_pages: list = []
    for i, (name, node_id) in enumerate(node_id_by_name.items(), 1):
        reporter.step(i, len(node_id_by_name),
                      f"rendering & embedding pages {i}/{len(node_id_by_name)} · {embed_via}")
        node = session.get(Node, node_id)
        if node is None:
            continue
        body = render_entity_page_from_db(session, node)
        page = upsert_page(session, brain_id, path=f"entities/{slugify(node.name)}.md",
                           kind="entity", body=body, embedding=embed_llm.embed(body))
        upserted_pages.append(page)

    # second pass: now that all touched pages exist, materialize the [[wikilink]] graph
    # (PageLink rows) so orphan/backlink analysis is meaningful and prune won't treat
    # genuinely interlinked pages as orphans. Flush first so link targets are resolvable.
    session.flush()
    for page in upserted_pages:
        rebuild_page_links(session, brain_id, page, extract_wikilink_slugs(page.body))

    # source status + event log
    source.status = "ingested"
    source.ingested_at = datetime.now(timezone.utc)
    # source.title is the user/agent-supplied filename → sanitize it (anti log-spoof); the
    # entity/claim counts are server-composed and safe, so they stay outside the sanitized span.
    # B₁: mint the ingest Event through the sealing chokepoint (hash-chain over the Event log).
    record_event(session, brain_id=brain_id, kind="ingest",
                 summary=f"Ingested {_safe_log_summary(source.title)}: "
                         f"{len(plan.nodes)} entities, {len(plan.claims)} claims")
    session.flush()
    return (len(node_id_by_name), [str(nid) for nid in node_id_by_name.values()],
            len(silently_merged))
