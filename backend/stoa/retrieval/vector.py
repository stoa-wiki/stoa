import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from stoa.models import Chunk, Source
from stoa.retrieval.schemas import SeedHit


def vector_search(session: Session, brain_ids: list[uuid.UUID],
                  query_vec: list[float], k: int = 8) -> list[SeedHit]:
    """Stage 2: top-K nearest chunks by cosine distance, scoped to brain_ids."""
    dist = Chunk.embedding.cosine_distance(query_vec)
    stmt = (
        select(Chunk, Source.title, dist.label("dist"))
        .join(Source, Source.id == Chunk.source_id)
        .where(Chunk.brain_id.in_(brain_ids))
        .where(Chunk.embedding.isnot(None))
        .order_by(dist)
        .limit(k)
    )
    hits: list[SeedHit] = []
    for chunk, title, distance in session.execute(stmt):
        hits.append(SeedHit(
            kind="chunk", ref_id=str(chunk.id), brain_id=str(chunk.brain_id),
            text=chunk.text, score=float(distance), source_title=title or "",
        ))
    return hits
