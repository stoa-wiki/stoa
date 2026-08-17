"""The smart graph walk orchestrator: PPR diffusion + bridge-chunk promotion, with a
three-layer fallback so the user is never worse off than today.

  Layer 1  full-map PPR        (default; subgraph fits under ppr_max_nodes)
  Layer 2  bounded-subgraph PPR (very large graphs; ego-subgraph via the CTE — scale-safe)
  Layer 3  fixed-hop walk       (ANY failure: no seeds, import/compute error, non-finite — today's
                                 proven expand_graph; transparent note, never a broken answer)

Layers 1/2 are chosen inside extract_subgraph (its `mode`); layer 3 is this module's except-block."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from stoa.config import Settings
from stoa.models import Source
from stoa.retrieval.graph import _build_graph_context, expand_graph, extract_subgraph
from stoa.retrieval.ppr import PPRError, personalized_pagerank
from stoa.retrieval.promote import promote_bridge_chunks
from stoa.retrieval.schemas import GraphContextNode, SeedHit

# Invisible internal cap: the top-ranked PPR nodes that enter the "Knowledge graph" context
# section. Ranked best-first (vs today's unranked flood), so this is a strict improvement; not a
# user knob (UX-first). assemble_context still token-budgets on top of this.
_PPR_MAX_CONTEXT_NODES = 20


@dataclass
class WalkResult:
    graph_nodes: list[GraphContextNode] = field(default_factory=list)
    promoted_seeds: list[SeedHit] = field(default_factory=list)
    stage_detail: str = ""                 # graph_walk stage detail (which layer ran)
    note: str = ""                         # muted retrieval_note (e.g. "+2 via graph")


def _titles_for_sources(session: Session, brain_ids: list[uuid.UUID],
                        source_id_strs: list[str]) -> list[str]:
    """Resolve claim-provenance source uuids -> titles (the candidate-pool join key — titles are
    the stable identity the pool's SeedHits carry). Skips unparseable/missing ids quietly.
    Brain-scoped (defense-in-depth: the ids already come from brain-scoped graph nodes, but every
    query scopes by brain_id per the codebase convention — keeps a future refactor leak-proof)."""
    ids: list[uuid.UUID] = []
    for s in source_id_strs:
        try:
            ids.append(uuid.UUID(s))
        except (ValueError, TypeError, AttributeError):
            continue
    if not ids:
        return []
    rows = session.execute(
        select(Source.title).where(Source.brain_id.in_(brain_ids), Source.id.in_(ids))
    ).scalars().all()
    return [t for t in rows if t]


def smart_graph_walk(session: Session, settings: Settings, brain_ids: list[uuid.UUID],
                     seed_node_ids: list[uuid.UUID], *, candidate_pool: list[SeedHit],
                     existing_seeds: list[SeedHit], query: str = "") -> WalkResult:
    """Run PPR over the entity graph from `seed_node_ids`, rank the reached nodes, and promote the
    best chunk of any newly-discovered bridge source into the seed list (additive). Fails open to
    the fixed-hop walk on any error."""
    if not seed_node_ids:
        return WalkResult(stage_detail="ppr (no seed nodes)")
    try:
        sub = extract_subgraph(session, brain_ids, seed_node_ids,
                               max_nodes=settings.ppr_max_nodes, depth=settings.retrieval_graph_depth)
        if sub.n == 0 or not sub.seed_specificity:
            raise PPRError("empty subgraph or no seeds inside it")
        scores = personalized_pagerank(sub.n, sub.edges, sub.seed_specificity,
                                        damping=settings.ppr_damping)
        order = np.argsort(scores)[::-1]                       # best-first
        ranked_ids = [sub.node_ids[i] for i in order]
        graph_nodes = _build_graph_context(session, brain_ids, ranked_ids[:_PPR_MAX_CONTEXT_NODES])

        seed_set = set(seed_node_ids)
        new_nodes = [gn for gn in graph_nodes if uuid.UUID(gn.node_id) not in seed_set]
        eligible_titles = _titles_for_sources(
            session, brain_ids, [sid for gn in new_nodes for sid in gn.source_ids])
        promoted = promote_bridge_chunks(candidate_pool, existing_seeds, eligible_titles,
                                         settings.ppr_promote_k)
        note = f"+{len(promoted)} via graph" if promoted else ""
        return WalkResult(graph_nodes=graph_nodes, promoted_seeds=promoted,
                          stage_detail=f"ppr ({sub.mode}, {sub.n} nodes)", note=note)
    except Exception as exc:                                   # noqa: BLE001 — never break an answer
        graph_nodes = expand_graph(session, brain_ids, seed_node_ids,
                                   depth=settings.retrieval_graph_depth)
        return WalkResult(graph_nodes=graph_nodes, promoted_seeds=[],
                          stage_detail=f"fixed-hop fallback (ppr unavailable: {type(exc).__name__})",
                          note="graph walk degraded to fixed-hop")
