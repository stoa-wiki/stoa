"""Deep-copy a brain into a caller-owned duplicate.

`copy_brain` clones a brain's whole DB graph — sources, nodes, edges, claims, chunks, pages,
page-links — under a NEW brain id owned by the caller, remapping every intra-brain foreign key so
the copy is a valid, fully independent graph (no dangling refs, no cross-brain id leaks).

Raw source bytes are SHARED, not duplicated: each cloned Source keeps the original's `storage_uri`
verbatim. Raw uploads are immutable, so read-sharing them is correct and avoids copying blobs. The
new brain's on-disk bundle (which is keyed by the new id) is materialized separately by the caller
via `export_full` — this module only touches the DB, which is the source of truth for the copy.

Claims carry TWO self-referential FKs (claims.id → claims.id): `contradicts` and `superseded_by`
(the knowledge-decision attribution — the claim that replaced this one). Both need two passes:
create every new claim first (building the old→new id map), then wire both self-FKs from the map so
they point at the COPY's siblings, never leaking a source-brain claim id. A claim's `chunk_id` (the
passage it was extracted from) is remapped to the copied chunk's new id via `chunk_map` — chunks are
cloned with fresh ids here, so the raw source id would otherwise dangle at a foreign/stale chunk.
"""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from stoa.models import Brain, Chunk, Claim, Edge, Node, Page, PageLink, Source
from stoa.repository import create_brain


def copy_brain(session: Session, src_brain_id: uuid.UUID, *, name: str,
               owner_id: uuid.UUID | None) -> Brain:
    """Clone the brain at `src_brain_id` into a new brain named `name`, owned by `owner_id`.

    Returns the new Brain (flushed, so `.id` is populated). The caller is responsible for
    committing and for materializing the on-disk bundle."""
    src = session.get(Brain, src_brain_id)
    if src is None:
        raise ValueError(f"brain {src_brain_id} not found")

    new = create_brain(session, name=name, description=src.description,
                       embed_model_id=src.embed_model_id, embed_dim=src.embed_dim,
                       task_model_overrides=src.task_model_overrides,
                       reranker_model_id=src.reranker_model_id, owner_id=owner_id)
    # create_brain does not copy `conventions` (it's not a create-time arg on the route); carry it
    # over explicitly so the duplicate keeps the brain's per-brain schema/conventions doc.
    new.conventions = src.conventions
    session.flush()  # populate new.id
    new_id = new.id

    src_map: dict[uuid.UUID, uuid.UUID] = {}
    node_map: dict[uuid.UUID, uuid.UUID] = {}
    chunk_map: dict[uuid.UUID, uuid.UUID] = {}
    claim_map: dict[uuid.UUID, uuid.UUID] = {}
    page_map: dict[uuid.UUID, uuid.UUID] = {}

    # --- Sources (share raw bytes via verbatim storage_uri) ---
    for s in session.execute(select(Source).where(Source.brain_id == src_brain_id)).scalars():
        clone = Source(
            brain_id=new_id, title=s.title, context_note=s.context_note, description=s.description,
            storage_uri=s.storage_uri, converted_md_uri=s.converted_md_uri,
            denoised_md_uri=s.denoised_md_uri, denoise_enabled=s.denoise_enabled,
            content_type=s.content_type, status=s.status, ingested_at=s.ingested_at,
            staged_plan=s.staged_plan)
        session.add(clone)
        session.flush()
        src_map[s.id] = clone.id

    # --- Nodes ---
    for n in session.execute(select(Node).where(Node.brain_id == src_brain_id)).scalars():
        clone = Node(brain_id=new_id, type=n.type, name=n.name, aliases=n.aliases,
                     summary=n.summary, embedding=n.embedding)
        session.add(clone)
        session.flush()
        node_map[n.id] = clone.id

    # --- Edges (remap src/dst node ids + optional source id) ---
    for e in session.execute(select(Edge).where(Edge.brain_id == src_brain_id)).scalars():
        session.add(Edge(
            brain_id=new_id, src_node_id=node_map[e.src_node_id],
            dst_node_id=node_map[e.dst_node_id], relation=e.relation, weight=e.weight,
            source_id=src_map[e.source_id] if e.source_id is not None else None,
            created_at=e.created_at))

    # --- Chunks (remap source id; copy embedding + contextual fields verbatim) ---
    # Cloned BEFORE claims so claim.chunk_id can be remapped to the new chunk id in pass 1.
    for ch in session.execute(select(Chunk).where(Chunk.brain_id == src_brain_id)).scalars():
        clone = Chunk(
            brain_id=new_id, source_id=src_map[ch.source_id], text=ch.text, ordinal=ch.ordinal,
            embed_text=ch.embed_text, context=ch.context, embedding=ch.embedding)
        session.add(clone)
        session.flush()
        chunk_map[ch.id] = clone.id

    # --- Claims: pass 1 (create all, self-FKs left None), then map ids ---
    old_claims = list(session.execute(
        select(Claim).where(Claim.brain_id == src_brain_id)).scalars())
    for c in old_claims:
        clone = Claim(
            brain_id=new_id, node_id=node_map[c.node_id], text=c.text,
            source_id=src_map[c.source_id] if c.source_id is not None else None,
            status=c.status, contradicts=None, superseded_by=None, created_at=c.created_at,
            superseded_at=c.superseded_at,
            # Verbatim-span provenance + the faithfulness verdict are portable, so
            # they must survive a copy. source_quote/quote_start/quote_end/source_verified are plain
            # values (no FK), copied verbatim. chunk_id is an FK → chunks; remap it to the COPY's chunk
            # (chunks got fresh ids above), None-safe for legacy/unlocated-quote claims.
            chunk_id=chunk_map[c.chunk_id] if c.chunk_id is not None else None,
            source_quote=c.source_quote, quote_start=c.quote_start, quote_end=c.quote_end,
            source_verified=c.source_verified,
            # Carry the real-world validity into the copy so time-scoped facts survive
            # a brain duplicate. Plain timestamps (no FK to remap), so they copy verbatim.
            valid_from=c.valid_from, valid_to=c.valid_to, valid_precision=c.valid_precision)
        session.add(clone)
        session.flush()
        claim_map[c.id] = clone.id
    # --- Claims: pass 2 (wire the self-referential self-FKs via the map: contradicts + the
    # superseded_by knowledge-decision attribution — both point at sibling claims in THIS copy) ---
    for c in old_claims:
        if c.contradicts is not None or c.superseded_by is not None:
            new_claim = session.get(Claim, claim_map[c.id])
            if c.contradicts is not None:
                new_claim.contradicts = claim_map[c.contradicts]
            if c.superseded_by is not None:
                new_claim.superseded_by = claim_map[c.superseded_by]

    # --- Pages ---
    for p in session.execute(select(Page).where(Page.brain_id == src_brain_id)).scalars():
        clone = Page(brain_id=new_id, path=p.path, kind=p.kind, body=p.body,
                     embedding=p.embedding)
        session.add(clone)
        session.flush()
        page_map[p.id] = clone.id

    # --- PageLinks (remap src page + optional resolved page) ---
    for pl in session.execute(select(PageLink).where(PageLink.brain_id == src_brain_id)).scalars():
        session.add(PageLink(
            brain_id=new_id, src_page_id=page_map[pl.src_page_id], target_path=pl.target_path,
            resolved_page_id=page_map[pl.resolved_page_id] if pl.resolved_page_id is not None else None))

    session.flush()
    return new
