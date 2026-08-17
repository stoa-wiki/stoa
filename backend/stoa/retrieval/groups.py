"""Group brains by their pinned embedder so a multi-brain query stays correct when brains use
different embedding models. Embeddings from different models live in different vector spaces, so a
single KNN across mixed embedders is meaningless — we run one KNN per embedder group and fuse the
ranked seed lists by reciprocal-rank fusion (rank is comparable across spaces; raw cosine isn't).
The grouping also reports whether the query is mixed + a concise re-embed recommendation for the UI.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from stoa.models import Brain
from stoa.retrieval.schemas import SeedHit

RRF_K = 60  # standard reciprocal-rank-fusion damping constant


@dataclass
class EmbedderGrouping:
    # ordered list of (embed_model_id, [brain_id, ...]); the FIRST group's embedder is the anchor
    groups: list[tuple[str, list[uuid.UUID]]]
    names: dict[uuid.UUID, str] = field(default_factory=dict)

    @property
    def is_mixed(self) -> bool:
        return len(self.groups) > 1

    @property
    def note(self) -> str:
        """A concise, actionable warning for the chat UI (a later iteration renders the confirmation dialog;
        the CLI prints this line). Empty when not mixed."""
        if not self.is_mixed:
            return ""
        anchor_model = self.groups[0][0]
        others = [self.names.get(bid, str(bid)) for _, bids in self.groups[1:] for bid in bids]
        joined = ", ".join(f"'{n}'" for n in others)
        return (f"These brains use different embedding models, so results are merged approximately "
                f"(ranked, not scored). To unify, re-embed {joined} to '{anchor_model}'.")


def group_brains_by_embedder(session: Session, brain_ids: list[uuid.UUID]) -> EmbedderGrouping:
    """Build the grouping in a stable order: the first requested brain's embedder anchors group 0."""
    brains = {b.id: b for b in
              session.query(Brain).filter(Brain.id.in_(brain_ids)).all()}
    order: list[str] = []
    by_model: dict[str, list[uuid.UUID]] = {}
    names: dict[uuid.UUID, str] = {}
    for bid in brain_ids:  # preserve caller order so group 0 = the primary brain
        b = brains.get(bid)
        if b is None:
            continue
        model = b.embed_model_id or "(default)"
        names[bid] = b.name
        if model not in by_model:
            by_model[model] = []
            order.append(model)
        by_model[model].append(bid)
    return EmbedderGrouping(groups=[(m, by_model[m]) for m in order], names=names)


def rrf_merge(ranked_lists: list[list[SeedHit]], *, k: int) -> list[SeedHit]:
    """Reciprocal-rank fusion of per-group ranked seed lists. Each list is assumed ordered best
    first. Fused score for an item = Σ 1/(RRF_K + rank). Dedupes by (kind, ref_id); returns the top
    k by fused score. A single list is returned in its original order, truncated to k."""
    if len(ranked_lists) == 1:
        return ranked_lists[0][:k]
    fused: dict[tuple[str, str], float] = {}
    hit_by_key: dict[tuple[str, str], SeedHit] = {}
    for lst in ranked_lists:
        for rank, hit in enumerate(lst):
            key = (hit.kind, hit.ref_id)
            fused[key] = fused.get(key, 0.0) + 1.0 / (RRF_K + rank)
            hit_by_key.setdefault(key, hit)
    ranked = sorted(fused.items(), key=lambda kv: kv[1], reverse=True)
    return [hit_by_key[key] for key, _ in ranked[:k]]
