"""Vector-similarity entity resolution: find existing nodes that an extracted entity might
be the same as, for human review. Mirrors retrieval.vector.vector_search, but over
Node.embedding within a single brain."""
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from stoa.ingest.schemas import NodeCandidate
from stoa.models import Node


def node_vector_candidates(session: Session, brain_id: uuid.UUID, query_vec: list[float],
                           *, k: int, max_distance: float) -> list[NodeCandidate]:
    """Nearest existing nodes to query_vec within brain_id, by cosine distance, closest first.
    Drops nodes farther than max_distance and those without an embedding."""
    dist = Node.embedding.cosine_distance(query_vec)
    stmt = (
        select(Node, dist.label("dist"))
        .where(Node.brain_id == brain_id)
        .where(Node.embedding.isnot(None))
        .order_by(dist)
        .limit(k)
    )
    candidates: list[NodeCandidate] = []
    for node, distance in session.execute(stmt):
        if distance is None or float(distance) > max_distance:
            continue
        candidates.append(NodeCandidate(
            node_id=node.id, name=node.name, summary=node.summary or "", score=float(distance),
        ))
    return candidates
