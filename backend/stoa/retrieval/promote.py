"""The bridge-promotion step: additively promote a graph-discovered bridge document's best chunk into
the cited seed list.

When PPR crosses a multi-hop bridge (e.g. Dana -> Orion -> the Orion spec), the spec's chunk is
usually already in the WIDE candidate pool but ranked below seed_k — that's exactly why it wasn't
a seed. The graph 'vouches' for it, so we pull the highest-pool-ranked eligible chunk up into the
cited seeds. ADDITIVE ONLY: we never reorder or drop an existing seed, so this cannot reproduce
the reranker's exact-term-demotion regression by construction — it can only add recall."""
from __future__ import annotations

from stoa.retrieval.schemas import SeedHit


def promote_bridge_chunks(candidate_pool: list[SeedHit], existing_seeds: list[SeedHit],
                          eligible_titles: list[str], k: int) -> list[SeedHit]:
    """Up to `k` citable chunks from the rank-ordered `candidate_pool` whose source title is in
    `eligible_titles` (graph-discovered) and not already an existing seed. Pure; no DB."""
    if k <= 0 or not eligible_titles:
        return []
    eligible = set(eligible_titles)
    seen: set[tuple[str, str]] = {(s.source_title, s.text) for s in existing_seeds}
    promoted: list[SeedHit] = []
    for hit in candidate_pool:                 # best-first (RRF-fused order)
        if len(promoted) >= k:
            break
        if hit.kind != "chunk" or hit.source_title not in eligible:
            continue
        key = (hit.source_title, hit.text)
        if key in seen:
            continue
        seen.add(key)
        promoted.append(hit)
    return promoted
