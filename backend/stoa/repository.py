import uuid
from dataclasses import dataclass

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from stoa.models import Brain, Claim, Edge, Event, Node, Page, PageLink, Source


def create_brain(session: Session, name: str, description: str = "", conventions: str = "",
                 embed_model_id: str = "", embed_dim: int | None = None,
                 task_model_overrides: dict | None = None,
                 reranker_model_id: str = "",
                 owner_id: uuid.UUID | None = None,
                 calibrated_thresholds: dict | None = None) -> Brain:
    brain = Brain(name=name, description=description, conventions=conventions,
                  embed_model_id=embed_model_id, embed_dim=embed_dim,
                  task_model_overrides=task_model_overrides or None,
                  reranker_model_id=reranker_model_id, owner_id=owner_id,
                  calibrated_thresholds=calibrated_thresholds or None)
    session.add(brain)
    return brain


def get_brain(session: Session, brain_id: uuid.UUID) -> Brain | None:
    return session.get(Brain, brain_id)


def list_brains(session: Session, visible: set[uuid.UUID] | None = None) -> list[Brain]:
    """All brains, or only those in `visible` when a set is provided (identity-aware)."""
    q = select(Brain).order_by(Brain.created_at)
    if visible is not None:
        q = q.where(Brain.id.in_(visible))
    return list(session.execute(q).scalars())


def create_source(session: Session, brain_id: uuid.UUID, title: str, context_note: str,
                  storage_uri: str, content_type: str = "",
                  converted_md_uri: str | None = None, denoised_md_uri: str | None = None,
                  denoise_enabled: bool = True) -> Source:
    source = Source(brain_id=brain_id, title=title, context_note=context_note,
                    storage_uri=storage_uri, content_type=content_type,
                    converted_md_uri=converted_md_uri, denoised_md_uri=denoised_md_uri,
                    denoise_enabled=denoise_enabled)
    session.add(source)
    return source


def upsert_page(session: Session, brain_id: uuid.UUID, path: str, kind: str,
                body: str, embedding: list[float]) -> Page:
    """Update the page at (brain_id, path) in place, or insert it if absent.
    Keeps exactly one page per path so re-ingest refreshes rather than duplicates."""
    existing = session.execute(
        select(Page).where(Page.brain_id == brain_id).where(Page.path == path)
    ).scalars().first()
    if existing is not None:
        existing.kind = kind
        existing.body = body
        existing.embedding = embedding
        return existing
    page = Page(brain_id=brain_id, path=path, kind=kind, body=body, embedding=embedding)
    session.add(page)
    return page


def list_pages(session: Session, brain_id: uuid.UUID) -> list[Page]:
    """All pages in a brain, ordered by path (the live catalog / index)."""
    return list(session.execute(
        select(Page).where(Page.brain_id == brain_id).order_by(Page.path)
    ).scalars())


def get_page_by_path(session: Session, brain_id: uuid.UUID, path: str) -> Page | None:
    return session.execute(
        select(Page).where(Page.brain_id == brain_id).where(Page.path == path)
    ).scalars().first()


def page_outgoing_links(session: Session, page_id: uuid.UUID) -> list[PageLink]:
    """Outgoing [[wikilink]] edges from a page (resolved or dangling)."""
    return list(session.execute(
        select(PageLink).where(PageLink.src_page_id == page_id)
        .order_by(PageLink.target_path)
    ).scalars())


def page_backlinks(session: Session, page_id: uuid.UUID) -> list[Page]:
    """Pages that link TO the given page (resolved backlinks), ordered by path."""
    return list(session.execute(
        select(Page).join(PageLink, PageLink.src_page_id == Page.id)
        .where(PageLink.resolved_page_id == page_id)
        .order_by(Page.path)
    ).scalars())


def list_events(session: Session, brain_id: uuid.UUID, limit: int = 200) -> list[Event]:
    """Brain timeline (the live log): events newest-first, capped at `limit`."""
    return list(session.execute(
        select(Event).where(Event.brain_id == brain_id)
        .order_by(Event.ts.desc()).limit(limit)
    ).scalars())


def rebuild_page_links(session: Session, brain_id: uuid.UUID, src_page: Page,
                       target_slugs: list[str]) -> None:
    """Replace src_page's outgoing PageLink rows with one per target slug, resolving each
    to an existing page at `entities/<slug>.md` when present (else left unresolved/dangling).
    This materializes the [[wikilink]] graph so orphan/backlink analysis is meaningful."""
    session.execute(delete(PageLink).where(PageLink.src_page_id == src_page.id))
    for slug in target_slugs:
        target_path = f"entities/{slug}.md"
        target = session.execute(
            select(Page).where(Page.brain_id == brain_id).where(Page.path == target_path)
        ).scalars().first()
        session.add(PageLink(brain_id=brain_id, src_page_id=src_page.id,
                             target_path=target_path,
                             resolved_page_id=target.id if target else None))


@dataclass
class Concept:
    """One row in the concepts/entities listing: the Node plus its degree (incident edge
    count) and active-claim count — the two derived signals the gallery cards surface. The full
    detail view (claims + relationships + provenance) reuses `lookup_entity`, not this.

    `type_label` is the node's CANONICAL type resolved through the vocabulary alias chain
    (a merged type's nodes surface under the survivor), falling back to the raw `node.type` when the node
    has no canonical mapping. `node.type` still carries the raw LLM label (never overwritten)."""
    node: Node
    degree: int
    claim_count: int
    type_label: str = ""


@dataclass
class ConceptPage:
    """A paged slice of a brain's concepts. `total` is the count of the FILTERED set (so the
    client can page correctly); `types` is the brain's full distinct type set (for filter chips,
    independent of the current page/filter)."""
    concepts: list[Concept]
    total: int
    types: list[str]


def list_concepts(session: Session, brain_id: uuid.UUID, *, type_filter: str | None = None,
                  limit: int = 100, offset: int = 0) -> ConceptPage:
    """List a brain's graph nodes (the extracted concepts/entities) for the gallery, paged and
    optionally filtered by `type`, each annotated with its degree (incident edges) and active-claim
    count. Ordered by name (case-insensitive) for a stable, deterministic paging order. Strictly
    brain-scoped — a node in another brain is never returned. Counts are computed with two grouped
    aggregate queries over ONLY the page's node ids (not per-row N+1), so a large brain pages
    cheaply. Visibility/authz is enforced upstream (authorize_brain) — this is the data layer."""
    from stoa.vocab import brain_type_label_map
    limit = max(1, limit)
    # Resolve each node's CANONICAL type through the vocabulary alias chain, so a merged
    # type's nodes surface under the survivor and filtering-by-type is consistent. Falls back to the raw
    # `Node.type` for an unmapped (legacy/pre-vocab) node. One in-memory map per call (bounded by # types).
    label_map = brain_type_label_map(session, brain_id)   # entity_type id -> surviving canonical label

    def _label(node) -> str:
        if node.canonical_type_id is not None and node.canonical_type_id in label_map:
            return label_map[node.canonical_type_id]
        return node.type or "entity"

    base = select(Node).where(Node.brain_id == brain_id)
    if type_filter:
        # Canonical-consistent: a node matches when its canonical type resolves to `type_filter`, OR
        # (unmapped) its raw type equals it — so a merged type's nodes all match the SURVIVOR label.
        matching_ids = [tid for tid, lbl in label_map.items() if lbl == type_filter]
        conds = [Node.canonical_type_id.is_(None) & (Node.type == type_filter)]
        if matching_ids:
            conds.append(Node.canonical_type_id.in_(matching_ids))
        base = base.where(or_(*conds))

    total = session.scalar(
        select(func.count()).select_from(base.subquery())) or 0

    # Distinct canonical types across the WHOLE brain (filter chips independent of page/filter): the
    # surviving labels of the canonical_type_ids in use, PLUS the raw types of any unmapped nodes.
    types_set: set[str] = set()
    for tid in session.execute(
        select(Node.canonical_type_id).where(Node.brain_id == brain_id)
        .where(Node.canonical_type_id.isnot(None)).distinct()).scalars():
        if tid in label_map:
            types_set.add(label_map[tid])
    for raw in session.execute(
        select(Node.type).where(Node.brain_id == brain_id)
        .where(Node.canonical_type_id.is_(None)).distinct()).scalars():
        if raw:
            types_set.add(raw)
    types = sorted(types_set)

    nodes = list(session.execute(
        base.order_by(func.lower(Node.name), Node.id).limit(limit).offset(offset)).scalars())
    node_ids = [n.id for n in nodes]
    if not node_ids:
        return ConceptPage(concepts=[], total=total, types=types)

    # Degree = incident edges (either direction), counted in ONE grouped query per direction and
    # summed in Python — a node can be both a src and a dst, so we add the two per-node counts.
    degree: dict[uuid.UUID, int] = {nid: 0 for nid in node_ids}
    for col in (Edge.src_node_id, Edge.dst_node_id):
        for nid, cnt in session.execute(
            select(col, func.count()).where(Edge.brain_id == brain_id)
            .where(col.in_(node_ids)).group_by(col)).all():
            degree[nid] = degree.get(nid, 0) + cnt

    claim_counts: dict[uuid.UUID, int] = {nid: 0 for nid in node_ids}
    for nid, cnt in session.execute(
        select(Claim.node_id, func.count()).where(Claim.node_id.in_(node_ids))
        .where(Claim.status == "active").group_by(Claim.node_id)).all():
        claim_counts[nid] = cnt

    concepts = [Concept(node=n, degree=degree.get(n.id, 0), claim_count=claim_counts.get(n.id, 0),
                        type_label=_label(n))
                for n in nodes]
    return ConceptPage(concepts=concepts, total=total, types=types)


@dataclass
class GraphVizNode:
    id: str        # node uuid as str
    label: str     # display name
    type: str      # entity type (drives the --type-* palette)


@dataclass
class GraphVizEdge:
    id: str        # edge uuid as str (stable key for the client)
    source: str    # src node uuid as str
    target: str    # dst node uuid as str
    relation: str  # relation label + direction (source→target)


@dataclass
class GraphView:
    """A viz-ready, bounded snapshot of a brain's graph. `mode`: "full" (small brain, whole graph),
    "seeded" (large brain, top-N-by-degree core), or "focus" (ego-subgraph around a focus node).
    `total_nodes` is the brain's true node count; `truncated` says nodes and/or edges were capped."""
    nodes: list[GraphVizNode]
    edges: list[GraphVizEdge]
    mode: str
    total_nodes: int
    truncated: bool
    focus: str | None = None


def graph_for_viz(session: Session, brain_id: uuid.UUID, *, max_nodes: int = 300,
                  max_edges: int = 2000, focus_node_id: uuid.UUID | None = None,
                  depth: int = 1) -> GraphView:
    """Shape a brain's graph for the interactive viz, ADAPTIVELY bounded so the payload never
    explodes (best-UX, no user knob):

      • focus set  → an ego-subgraph `depth` hops around `focus_node_id` (expand-on-click), reusing
                     the retrieval recursive-CTE traversal (`_expanded_node_ids`). mode="focus".
      • small brain (node count <= max_nodes) → the FULL graph (the whole-brain constellation).
                     mode="full".
      • large brain → a "seeded" core of the top-`max_nodes` nodes BY DEGREE (the hubs the user
                     wants to see first); expand-on-click then pulls neighborhoods via focus.
                     mode="seeded".

    Edges are always restricted to pairs where BOTH endpoints are in the returned node set (so no
    dangling endpoints, and a stray cross-brain edge can't leak another brain's node), capped at
    `max_edges`. Strictly brain-scoped; visibility/authz is enforced upstream (authorize_brain)."""
    from stoa.retrieval.graph import _expanded_node_ids

    max_nodes = max(1, max_nodes)
    total = session.scalar(
        select(func.count(Node.id)).where(Node.brain_id == brain_id)) or 0

    truncated = False
    if focus_node_id is not None:
        node_ids = list(_expanded_node_ids(session, [brain_id], [focus_node_id], depth))
        mode = "focus"
        # A focus ego-subgraph can still be large on a hub — cap it too, but ALWAYS retain the
        # focus node the user clicked (even if its own degree is low relative to its neighbors).
        if len(node_ids) > max_nodes:
            top = _top_nodes_by_degree(session, brain_id, node_ids, max_nodes)
            if focus_node_id not in set(top):
                top = [focus_node_id] + top[:max_nodes - 1]
            node_ids = top
            truncated = True
    elif total <= max_nodes:
        node_ids = list(session.execute(
            select(Node.id).where(Node.brain_id == brain_id)).scalars())
        mode = "full"
    else:
        node_ids = _top_nodes_by_degree(
            session, brain_id,
            list(session.execute(select(Node.id).where(Node.brain_id == brain_id)).scalars()),
            max_nodes)
        mode = "seeded"
        truncated = True

    from stoa.vocab import brain_type_label_map
    # Surface each node's CANONICAL type (resolved through the alias chain) for the --type-*
    # palette, so a merged type's nodes render under the survivor; unmapped nodes keep their raw type.
    label_map = brain_type_label_map(session, brain_id)

    def _type_label(type_, ctid) -> str:
        if ctid is not None and ctid in label_map:
            return label_map[ctid]
        return type_ or "entity"

    id_set = set(node_ids)
    node_rows = session.execute(
        select(Node.id, Node.name, Node.type, Node.canonical_type_id)
        .where(Node.id.in_(node_ids))).all() if node_ids else []
    nodes = [GraphVizNode(id=str(nid), label=name, type=_type_label(type_, ctid))
             for nid, name, type_, ctid in node_rows]

    edges: list[GraphVizEdge] = []
    if id_set:
        edge_rows = session.execute(
            select(Edge.id, Edge.src_node_id, Edge.dst_node_id, Edge.relation)
            .where(Edge.brain_id == brain_id)
            .where(Edge.src_node_id.in_(id_set))
            .where(Edge.dst_node_id.in_(id_set))
            .limit(max_edges + 1)).all()
        if len(edge_rows) > max_edges:
            edge_rows = edge_rows[:max_edges]
            truncated = True
        edges = [GraphVizEdge(id=str(eid), source=str(s), target=str(d), relation=rel)
                 for eid, s, d, rel in edge_rows]

    return GraphView(nodes=nodes, edges=edges, mode=mode, total_nodes=total,
                     truncated=truncated, focus=str(focus_node_id) if focus_node_id else None)


def _top_nodes_by_degree(session: Session, brain_id: uuid.UUID,
                         candidate_ids: list[uuid.UUID], k: int) -> list[uuid.UUID]:
    """The `k` highest-degree nodes among `candidate_ids` (incident edges, either direction),
    brain-scoped. Ties + zero-degree nodes break by id for determinism. One grouped query per
    direction; no per-node N+1."""
    if not candidate_ids:
        return []
    degree: dict[uuid.UUID, int] = {nid: 0 for nid in candidate_ids}
    cand = set(candidate_ids)
    for col in (Edge.src_node_id, Edge.dst_node_id):
        for nid, cnt in session.execute(
            select(col, func.count()).where(Edge.brain_id == brain_id)
            .where(col.in_(candidate_ids)).group_by(col)).all():
            if nid in cand:
                degree[nid] = degree.get(nid, 0) + cnt
    ranked = sorted(candidate_ids, key=lambda nid: (-degree.get(nid, 0), str(nid)))
    return ranked[:k]


@dataclass
class EntityRelationship:
    relation: str
    other_name: str
    direction: str  # "out" (this→other) | "in" (other→this)


@dataclass
class EntityLookup:
    node: Node
    claims: list[Claim]
    relationships: list[EntityRelationship]
    truncated: bool = False  # True when claims/relationships were capped (the view is partial)


def lookup_entity(session: Session, brain_id: uuid.UUID, name: str,
                  *, include_superseded: bool = False,
                  max_claims: int = 50, max_rels: int = 50) -> EntityLookup | None:
    """Resolve a node by name OR alias within a brain, then load its claims + relationships.
    Matching is case-insensitive on both name and alias — mirroring the ingest reconciler
    (reconcile._match_name_or_alias), since the pipeline stores aliases lowercased. Returns None
    if no node matches. Claims are returned in chronological order; superseded ones are included
    only when include_superseded (detail='full') — the 'maintained over time' view. Relationships
    list both directions with the neighbor name. `truncated` is set when a cap was hit."""
    node = session.execute(
        select(Node).where(
            Node.brain_id == brain_id,
            or_(func.lower(Node.name) == name.lower(),
                Node.aliases.contains([name.lower()])),
        ).limit(1)
    ).scalars().first()
    if node is None:
        return None

    claim_q = select(Claim).where(Claim.node_id == node.id)
    if not include_superseded:
        claim_q = claim_q.where(Claim.status == "active")
    # Fetch cap+1 so we can tell the caller the view was truncated (no silent drop).
    claims_fetched = list(session.execute(
        claim_q.order_by(Claim.created_at).limit(max_claims + 1)).scalars())
    claims = claims_fetched[:max_claims]

    edges_out = list(session.execute(
        select(Edge).where(Edge.src_node_id == node.id).limit(max_rels + 1)).scalars())
    edges_in = list(session.execute(
        select(Edge).where(Edge.dst_node_id == node.id).limit(max_rels + 1)).scalars())
    truncated = (len(claims_fetched) > max_claims
                 or len(edges_out) > max_rels or len(edges_in) > max_rels)
    edges_out = edges_out[:max_rels]
    edges_in = edges_in[:max_rels]

    # Batch the neighbor-name lookup into ONE query (house pattern, retrieval/graph.py).
    neighbor_ids = {e.dst_node_id for e in edges_out} | {e.src_node_id for e in edges_in}
    name_by_id = {nid: nm for nid, nm in session.execute(
        select(Node.id, Node.name).where(Node.id.in_(neighbor_ids))).all()} if neighbor_ids else {}

    def _name(nid):
        return name_by_id.get(nid, "(unknown)")

    rels = [EntityRelationship(relation=e.relation, other_name=_name(e.dst_node_id), direction="out")
            for e in edges_out]
    rels += [EntityRelationship(relation=e.relation, other_name=_name(e.src_node_id), direction="in")
             for e in edges_in]
    return EntityLookup(node=node, claims=claims, relationships=rels, truncated=truncated)
