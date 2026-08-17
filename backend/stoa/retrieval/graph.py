import uuid
from dataclasses import dataclass, field

from sqlalchemy import case, func, literal, or_, select
from sqlalchemy.orm import Session

from stoa.config import Settings
from stoa.ingest.resolve import node_vector_candidates
from stoa.ingest.valid_time import format_interval
from stoa.models import Claim, Edge, Node
from stoa.retrieval.schemas import GraphContextNode


def nodes_for_chunks(session: Session, brain_ids: list[uuid.UUID],
                     chunk_texts: list[str], *,
                     chunk_embeddings: list[list[float]] | None = None,
                     settings: Settings | None = None,
                     seed_max_distance_by_brain: dict[uuid.UUID, float] | None = None,
                     ) -> list[uuid.UUID]:
    """Seed the PPR graph walk with the nodes the seed chunks refer to.

    Two ADDITIVE signals, UNIONed (belt-and-suspenders — exact-name seeding is never regressed):

      1. Substring (the original Phase-3 cheap link): a node whose stored name literally appears in
         the joined seed-chunk text. Always kept.
      2. Vector (G1): the cosine-nearest nodes to each seed-chunk embedding, within the brain. This
         reaches an entity referenced only by a SYNONYM/paraphrase (embedding-near but NOT a
         substring) — without it that entity's whole subgraph was silently lost from retrieval.
         Reuses the shared `node_vector_candidates` cosine query (one implementation, no duplicated
         SQL); that query is brain-scoped and already skips nodes without an embedding.

    Vector seeding is on by default (`settings.retrieval_seed_vector`). It is skipped — restoring the
    original substring-only behavior for A/B — when `settings` is omitted, the flag is off, or no
    `chunk_embeddings` are supplied. Never seeds cross-brain: each brain is queried independently and
    only its own nodes can match.

    Per-embedder seed ceiling: `seed_max_distance_by_brain` maps a brain to its calibrated
    `seed_max_distance` (the embedder-specific "close enough to seed" ceiling — cosine geometry is
    per-embedder, so a fixed 0.25 means different things on different embedders). A brain absent from
    the map (or the map itself being None) uses `settings.retrieval_seed_max_distance` — so a
    NULL-calibration brain + the default Titan user are BYTE-IDENTICAL to before. Resolved PER BRAIN so
    one calibrated brain never loosens a co-queried NULL/Titan brain's seed step.
    """
    candidates = session.execute(
        select(Node).where(Node.brain_id.in_(brain_ids))
    ).scalars().all()
    blob = "\n".join(chunk_texts).lower()
    node_ids: set[uuid.UUID] = {n.id for n in candidates if n.name.lower() in blob}

    if settings is not None and settings.retrieval_seed_vector and chunk_embeddings:
        default_max = settings.retrieval_seed_max_distance
        for brain_id in brain_ids:                     # per-brain → cannot pull a cross-brain node
            max_distance = default_max
            if seed_max_distance_by_brain is not None:
                max_distance = seed_max_distance_by_brain.get(brain_id, default_max)
            for emb in chunk_embeddings:
                for cand in node_vector_candidates(
                        session, brain_id, emb,
                        k=settings.retrieval_seed_vector_k,
                        max_distance=max_distance):
                    node_ids.add(cand.node_id)

    # Stable, DB-independent order (the union is a set); downstream is order-independent (PPR
    # re-ranks; the fixed-hop fallback re-sorts), but a deterministic return keeps traces reproducible.
    return sorted(node_ids, key=str)


def _expanded_node_ids(session: Session, brain_ids: list[uuid.UUID],
                       seed_node_ids: list[uuid.UUID], depth: int) -> set[uuid.UUID]:
    """Walk the edge graph out to `depth` hops from the seeds via a recursive CTE,
    in either direction, scoped to `brain_ids`. Returns seeds + all reachable nodes.

    Termination is bounded by `depth` (the recursive step only fires while level < depth),
    so cycles (A->B->A) are safe regardless of how they're connected.
    """
    if depth < 1:
        return set(seed_node_ids)

    # Base: seed nodes at level 0 (restricted to brain scope so a stray cross-brain seed
    # can't pull in another brain's neighborhood).
    base = (
        select(Node.id.label("node_id"), literal(0).label("level"))
        .where(Node.id.in_(seed_node_ids))
        .where(Node.brain_id.in_(brain_ids))
    )
    walk = base.cte("walk", recursive=True)

    # Recursive step: from each frontier node, hop along any incident edge (either
    # direction) to its other endpoint, incrementing the level, while level < depth.
    neighbor = case(
        (Edge.src_node_id == walk.c.node_id, Edge.dst_node_id),
        else_=Edge.src_node_id,
    )
    step = (
        select(neighbor.label("node_id"), (walk.c.level + 1).label("level"))
        .where(Edge.brain_id.in_(brain_ids))
        .where(or_(Edge.src_node_id == walk.c.node_id,
                   Edge.dst_node_id == walk.c.node_id))
        .where(walk.c.level < depth)
    )
    walk = walk.union(step)

    rows = session.execute(select(walk.c.node_id).distinct()).scalars().all()
    return set(rows) | set(seed_node_ids)


@dataclass
class Subgraph:
    """An in-memory subgraph ready for PPR. `node_ids` index order == matrix index.
    `edges` are (src_idx, dst_idx, weight). `seed_specificity` maps a seed node's matrix
    index -> its specificity weight (teleport mass). `mode` is "full" | "bounded"."""
    node_ids: list[uuid.UUID] = field(default_factory=list)
    edges: list[tuple[int, int, float]] = field(default_factory=list)
    seed_specificity: dict[int, float] = field(default_factory=dict)
    mode: str = "full"

    @property
    def n(self) -> int:
        return len(self.node_ids)


def node_specificity(session: Session, brain_ids: list[uuid.UUID],
                     node_ids: list[uuid.UUID]) -> dict[uuid.UUID, float]:
    """s_i = 1 / (distinct active-claim sources for the node); 1.0 when unknown. Down-weights
    generic 'hub' entities that appear across many documents (HippoRAG node specificity) — without
    it, undirecting the graph lets hubs dominate the diffusion (research B6, mandatory not optional)."""
    if not node_ids:
        return {}
    rows = session.execute(
        select(Claim.node_id, func.count(func.distinct(Claim.source_id)))
        .where(Claim.brain_id.in_(brain_ids))
        .where(Claim.node_id.in_(node_ids))
        .where(Claim.status == "active")
        .where(Claim.source_id.isnot(None))
        .group_by(Claim.node_id)
    ).all()
    counts = {nid: cnt for nid, cnt in rows}
    return {nid: (1.0 / counts[nid] if counts.get(nid) else 1.0) for nid in node_ids}


def extract_subgraph(session: Session, brain_ids: list[uuid.UUID],
                     seed_node_ids: list[uuid.UUID], *, max_nodes: int, depth: int) -> Subgraph:
    """Pull the graph PPR diffuses over into memory. Layer 1 (full): the whole brain graph when
    it fits under `max_nodes` — nothing pre-excluded, so a bridge is never clipped. Layer 2
    (bounded): for very large graphs, a depth-`depth` ego-subgraph around the seeds via the
    existing recursive CTE (scale-safe). Reports which via `mode`."""
    total = session.scalar(
        select(func.count(Node.id)).where(Node.brain_id.in_(brain_ids))) or 0
    if total <= max_nodes:
        node_ids = list(session.execute(
            select(Node.id).where(Node.brain_id.in_(brain_ids))).scalars().all())
        mode = "full"
    else:
        node_ids = list(_expanded_node_ids(session, brain_ids, seed_node_ids, depth))
        mode = "bounded"

    idx = {nid: i for i, nid in enumerate(node_ids)}
    edge_rows = session.execute(
        select(Edge.src_node_id, Edge.dst_node_id, Edge.weight)
        .where(Edge.brain_id.in_(brain_ids))
        .where(Edge.src_node_id.in_(node_ids))
        .where(Edge.dst_node_id.in_(node_ids))
    ).all()
    edges = [(idx[s], idx[d], float(w if w is not None else 1.0))
             for s, d, w in edge_rows if s in idx and d in idx]

    spec = node_specificity(session, brain_ids, [nid for nid in seed_node_ids if nid in idx])
    seed_specificity = {idx[nid]: spec.get(nid, 1.0) for nid in seed_node_ids if nid in idx}
    return Subgraph(node_ids=node_ids, edges=edges, seed_specificity=seed_specificity, mode=mode)


def _build_graph_context(session: Session, brain_ids: list[uuid.UUID],
                         node_ids: list[uuid.UUID]) -> list[GraphContextNode]:
    """Build GraphContextNode objects for `node_ids`, PRESERVING the input order (so a PPR
    ranking survives into the assembled context). Loads outgoing relations + active claims +
    claim-provenance sources, exactly as the walk did before — just order-aware and reusable."""
    if not node_ids:
        return []
    nodes = session.execute(select(Node).where(Node.id.in_(node_ids))).scalars().all()
    by_id = {n.id: n for n in nodes}
    name_by_id = {n.id: n.name for n in nodes}

    edges = session.execute(
        select(Edge).where(Edge.brain_id.in_(brain_ids))
        .where(Edge.src_node_id.in_(node_ids))
    ).scalars().all()
    rels_by_node: dict[uuid.UUID, list[str]] = {}
    for e in edges:
        target = name_by_id.get(e.dst_node_id, "?")
        rels_by_node.setdefault(e.src_node_id, []).append(f"{e.relation} -> {target}")

    claims = session.execute(
        select(Claim).where(Claim.node_id.in_(node_ids)).where(Claim.status == "active")
    ).scalars().all()
    claims_by_node: dict[uuid.UUID, list[str]] = {}
    claim_sources_by_node: dict[uuid.UUID, set[uuid.UUID]] = {}
    for c in claims:
        # Answer-level temporal context: fold any valid-time into the claim string so the synthesis
        # prompt can contrast open/ongoing ("since 2022") vs closed/historical ("2018–2022") values.
        # A claim WITHOUT valid-time → format_interval returns None → bare text, BYTE-IDENTICAL to before.
        iv = format_interval(c.valid_from, c.valid_to, c.valid_precision)
        claims_by_node.setdefault(c.node_id, []).append(f"{c.text} ({iv})" if iv else c.text)
        if c.source_id is not None:
            claim_sources_by_node.setdefault(c.node_id, set()).add(c.source_id)

    out: list[GraphContextNode] = []
    for nid in node_ids:                       # PRESERVE order (PPR rank, best-first)
        n = by_id.get(nid)
        if n is None:
            continue
        out.append(GraphContextNode(
            node_id=str(n.id), brain_id=str(n.brain_id), name=n.name, type=n.type,
            summary=n.summary or "",
            relations=rels_by_node.get(n.id, []),
            claims=claims_by_node.get(n.id, []),
            source_ids=[str(s) for s in claim_sources_by_node.get(n.id, set())],
        ))
    return out


def expand_graph(session: Session, brain_ids: list[uuid.UUID],
                 seed_node_ids: list[uuid.UUID], depth: int = 1) -> list[GraphContextNode]:
    """Stage 3 (the PROVEN fixed-hop walk; now also the smart walk's layer-3 fallback): from seed nodes,
    walk out `depth` hops (default 1) and gather the reached nodes with their active claims and
    outgoing relations attached. Unchanged external behavior.

    `depth` is configurable (STOA_RETRIEVAL_GRAPH_DEPTH) — deeper traversal surfaces facts
    that are connected but dissimilar to the question, which plain vector search misses.
    """
    if not seed_node_ids:
        return []
    node_ids = _expanded_node_ids(session, brain_ids, seed_node_ids, depth)
    # `_expanded_node_ids` returns a `set` (non-deterministic iteration order). Sort by the UUID
    # string for a stable, DB-independent total order so this OFF/fallback path reproduces the
    # frozen eval baseline exactly run-to-run (the PPR-off arm must be a fixed control). The PPR
    # path passes its own argsort rank order through `_build_graph_context`, which is preserved.
    return _build_graph_context(session, brain_ids, sorted(node_ids, key=str))
