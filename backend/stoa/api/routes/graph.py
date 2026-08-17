"""Knowledge-graph exploration endpoints — the Wiki view-switcher surfaces:

  GET /brains/{id}/concepts                    — concepts/entities gallery listing (paged, filtered).
  GET /brains/{id}/graph                        — interactive graph data (adaptively bounded).
  GET /brains/{id}/concepts/{node_id}           — structured facts for ONE concept (the facts card).
  GET /brains/{id}/concepts/{node_id}/history   — that concept's fact-history timeline (newest-first).

All are READ-ONLY and visibility-scoped via require_brain("read") (→ authorize_brain), so a
caller can only ever see a brain it owns or has been granted; an unknown/foreign node is a
brain-scoped 404 (never a cross-tenant leak). The endpoints are independent — a failure shaping
the graph never breaks the concepts list (they don't share a codepath), honoring the resiliency
"degrade independently" rule.
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from stoa.api.deps import get_session, get_settings_dep
from stoa.api.schemas import (
    AddedByOut, BuiltFromOut, ConceptDetailOut, ConceptOut, ConceptsPageOut,
    GraphEdgeOut, GraphNodeOut, GraphOut, HistoryEventOut, KeyClaimOut, RelatedNodeOut,
)
from stoa.auth.deps import require_brain
from stoa.config import Settings
from stoa.ingest.history import history_events
from stoa.ingest.pages import slugify
from stoa.models import Chunk, Claim, Edge, Node, Source
from stoa.repository import graph_for_viz, list_concepts

router = APIRouter()

# Server-side clamp so an abusive/large ?limit can never OOM the query or the client. The default
# page (100) is generous for a gallery; 500 is the hard ceiling one request may pull.
_MAX_CONCEPTS_LIMIT = 500


@router.get("/brains/{brain_id}/concepts", response_model=ConceptsPageOut)
def list_brain_concepts(
    bid: uuid.UUID = Depends(require_brain("read")),
    session: Session = Depends(get_session),
    type: str | None = Query(None, description="filter to a single entity type (person/org/…)"),
    limit: int = Query(100, ge=1, description="page size (clamped server-side)"),
    offset: int = Query(0, ge=0),
) -> ConceptsPageOut:
    """The brain's extracted concepts/entities, paged + optionally type-filtered, each with its
    degree (incident edges) and active-claim count. Visibility-scoped by require_brain."""
    limit = min(limit, _MAX_CONCEPTS_LIMIT)
    page = list_concepts(session, bid, type_filter=type, limit=limit, offset=offset)
    return ConceptsPageOut(
        # `type` is the node's CANONICAL type resolved through the vocabulary alias chain
        # (list_concepts.type_label) — a merged type's nodes surface under the survivor; the raw label
        # is preserved on the node. Falls back to the raw type for an unmapped (legacy) node.
        concepts=[ConceptOut(id=str(c.node.id), name=c.node.name, type=c.type_label or "entity",
                             aliases=list(c.node.aliases or []), summary=c.node.summary or "",
                             degree=c.degree, claim_count=c.claim_count)
                  for c in page.concepts],
        total=page.total, types=page.types)


@router.get("/brains/{brain_id}/graph", response_model=GraphOut)
def get_brain_graph(
    bid: uuid.UUID = Depends(require_brain("read")),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings_dep),
    focus: str | None = Query(None, description="node id to center an ego-subgraph on (expand-on-click)"),
    depth: int = Query(1, ge=1, le=3, description="hops out from the focus node"),
) -> GraphOut:
    """Viz-ready graph data, ADAPTIVELY bounded (best-UX, no user knob): a small brain (<= the
    node cap) returns its FULL graph; a large brain returns a "seeded" top-N-by-degree core; a
    `focus` request returns the ego-subgraph `depth` hops around that node. Visibility-scoped by
    require_brain. A `focus` id that isn't a node in THIS brain is 404 (never a cross-brain leak)."""
    focus_id: uuid.UUID | None = None
    if focus:
        try:
            focus_id = uuid.UUID(focus)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="focus node not found")
        # The focus node must exist WITHIN this brain — reusing the scoped brain id (bid) so a
        # focus id pointing at another brain's node can never seed a cross-brain traversal.
        exists = session.query(Node.id).filter(Node.id == focus_id, Node.brain_id == bid).first()
        if exists is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="focus node not found")

    view = graph_for_viz(session, bid, max_nodes=settings.graph_viz_max_nodes,
                         max_edges=settings.graph_viz_max_edges,
                         focus_node_id=focus_id, depth=depth)
    return GraphOut(
        nodes=[GraphNodeOut(id=n.id, label=n.label, type=n.type) for n in view.nodes],
        edges=[GraphEdgeOut(id=e.id, source=e.source, target=e.target, relation=e.relation)
               for e in view.edges],
        mode=view.mode, total_nodes=view.total_nodes, truncated=view.truncated, focus=view.focus)


@router.get("/brains/{brain_id}/concepts/{node_id}", response_model=ConceptDetailOut)
def get_concept_detail(node_id: str, bid: uuid.UUID = Depends(require_brain("read")),
                       session: Session = Depends(get_session)) -> ConceptDetailOut:
    """Structured facts for a concept: active claims (cited), outgoing relations (labeled),
    backlinks (incoming, labeled), built-from sources, and the wiki page_path for the prose.
    Brain-scoped 404 — no cross-tenant leak."""
    try:
        nid = uuid.UUID(node_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Concept not found.")
    node = session.get(Node, nid)
    if node is None or node.brain_id != bid:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Concept not found in this brain.")
    # Defense-in-depth: every secondary lookup is filtered on `bid` too, not just the node FK.
    # A same-brain FK invariant should hold, but explicitly scoping the Source/Claim joins means a
    # hypothetical cross-brain reference can never surface a foreign source title/uploader.
    claims = session.execute(
        select(Claim).where(Claim.node_id == nid, Claim.brain_id == bid, Claim.status == "active")
    ).scalars().all()
    out_edges = session.execute(select(Edge).where(Edge.src_node_id == nid)).scalars().all()
    in_edges = session.execute(select(Edge).where(Edge.dst_node_id == nid)).scalars().all()
    other_ids = {e.dst_node_id for e in out_edges} | {e.src_node_id for e in in_edges}
    nodes = {n.id: n for n in session.execute(select(Node).where(Node.id.in_(other_ids))).scalars()} if other_ids else {}
    src_ids = {c.source_id for c in claims if c.source_id} | {e.source_id for e in out_edges if e.source_id}
    srcs = {s.id: s for s in session.execute(
        select(Source).where(Source.id.in_(src_ids), Source.brain_id == bid)).scalars()} if src_ids else {}
    # Resolve each claim's located chunk → its ordinal, for the #passage-{ordinal}
    # deep-link. Brain-scoped like every other secondary lookup (a foreign chunk id can never leak an
    # ordinal). Claims with no chunk_id (legacy/unverified/imported) simply have no anchor.
    chunk_ids = {c.chunk_id for c in claims if c.chunk_id}
    chunk_ordinals = {cid: ordv for cid, ordv in session.execute(
        select(Chunk.id, Chunk.ordinal).where(Chunk.id.in_(chunk_ids), Chunk.brain_id == bid))
    } if chunk_ids else {}
    def _rel(edge, other_id):
        n = nodes.get(other_id)
        return RelatedNodeOut(id=str(other_id), name=n.name, type=n.type, relation=edge.relation) if n else None
    return ConceptDetailOut(
        id=str(node.id), name=node.name, type=node.type, aliases=list(node.aliases or []), summary=node.summary or "",
        key_claims=[KeyClaimOut(id=str(c.id), text=c.text,
                                source_id=str(c.source_id) if c.source_id else None,
                                source_title=srcs[c.source_id].title if (c.source_id and c.source_id in srcs) else None,
                                source_quote=c.source_quote,
                                # NULL (legacy, predates the gate) → verified; only an explicit False flags.
                                source_verified=c.source_verified is not False,
                                passage_ordinal=chunk_ordinals.get(c.chunk_id) if c.chunk_id else None,
                                # the claim's real-world validity interval (null for the
                                # undated majority → the facts card renders no interval chip).
                                valid_from=c.valid_from, valid_to=c.valid_to,
                                valid_precision=c.valid_precision)
                    for c in claims],
        related=[r for r in (_rel(e, e.dst_node_id) for e in out_edges) if r],
        backlinks=[r for r in (_rel(e, e.src_node_id) for e in in_edges) if r],
        built_from=[BuiltFromOut(source_id=str(s.id), title=s.title, content_type=s.content_type or "")
                    for s in srcs.values()],
        page_path=f"entities/{slugify(node.name)}.md")


@router.get("/brains/{brain_id}/concepts/{node_id}/history", response_model=list[HistoryEventOut])
def get_concept_history(node_id: str, bid: uuid.UUID = Depends(require_brain("read")),
                        session: Session = Depends(get_session)) -> list[HistoryEventOut]:
    """The concept's fact-history timeline (newest first). Brain-scoped 404."""
    try:
        nid = uuid.UUID(node_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Concept not found.")
    node = session.get(Node, nid)
    if node is None or node.brain_id != bid:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Concept not found in this brain.")
    events = history_events(session, nid, brain_id=bid)
    events.reverse()   # producer is ascending; the UI wants newest-first
    return [HistoryEventOut(kind=e["kind"], text=e["text"], at=e["at"], source_id=e["source_id"],
                            source_title=e["source_title"],
                            added_by=AddedByOut(**e["added_by"]) if e["added_by"] else None,
                            superseded_by_text=e.get("superseded_by_text"))
            for e in events]
