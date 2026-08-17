"""Lexical (keyword) seed list via Postgres native full-text search — the exact-term arm of
hybrid retrieval. Mirrors vector.py in shape so the fused list is interchangeable.

The `score` here is ts_rank_cd (higher = better), the OPPOSITE sign convention from vector.py's
cosine distance (lower = better). The two are NEVER compared numerically — retrieve() fuses by
RANK via rrf_merge — so no normalization is needed or wanted. websearch_to_tsquery is the
input-safe parser (Google-style queries; never raises on quotes/operators/junk).

OR-of-terms, not AND. `websearch_to_tsquery` AND-joins every content word, so a natural-language
question ("What does error HEL-503 mean?") would require the chunk to contain *every* word
('error' AND 'hel-503' AND 'mean') and miss the chunk that holds the identifier but not the filler
words — silently defeating the whole point of a keyword arm. A keyword/BM25 arm is OR-of-terms
ranked by relevance: we rewrite the `&` operators to `|` (a chunk matching ANY query term is a
candidate; ts_rank_cd then ranks by how many/how densely the terms hit). Phrase operators (`<->`,
emitted for hyphenated/compound tokens like `hel-503`) are preserved, so compound identifiers still
match as a unit. Built on the input-safe websearch parse, so raw user input still never raises.
"""
import uuid

from sqlalchemy import Text, cast, func, select
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.orm import Session

from stoa.models import Chunk, Source
from stoa.retrieval.schemas import SeedHit


def lexical_search(session: Session, brain_ids: list[uuid.UUID],
                   query: str, k: int = 8) -> list[SeedHit]:
    """Top-K chunks by full-text relevance (ts_rank_cd over the generated tsvector), scoped to
    brain_ids, ordered best-first. Empty list when nothing matches."""
    # OR-of-terms: websearch parses to an AND-query; rewrite '&' -> '|' (keeping '<->' phrases)
    # so any-term matches, ranked by cover density. Cast tsquery->text to rewrite, then back.
    websearch = func.websearch_to_tsquery("english", query)
    tsq = cast(func.replace(cast(websearch, Text), "&", "|"), TSQUERY)
    rank = func.ts_rank_cd(Chunk.textsearch, tsq)
    stmt = (
        select(Chunk, Source.title, rank.label("rank"))
        .join(Source, Source.id == Chunk.source_id)
        .where(Chunk.brain_id.in_(brain_ids))
        .where(Chunk.textsearch.op("@@")(tsq))
        .order_by(rank.desc())
        .limit(k)
    )
    hits: list[SeedHit] = []
    for chunk, title, score in session.execute(stmt):
        hits.append(SeedHit(
            kind="chunk", ref_id=str(chunk.id), brain_id=str(chunk.brain_id),
            text=chunk.text, score=float(score), source_title=title or "",
        ))
    return hits
