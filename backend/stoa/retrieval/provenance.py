"""Build the structured `sources[]` + gap-note from a completed retrieval — pure reads.

Kept OUT of pipeline.py so the hot retrieve() stays readable and these transparency layers are
independently testable + fail-open. Neither function ever raises to the caller: a failure here
degrades to fewer/no sources or no gap-note, never a broken answer (resiliency principle).
"""
from __future__ import annotations

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from stoa.retrieval.schemas import AnswerSource, Citation

log = logging.getLogger(__name__)

__all__ = ["build_sources", "build_sources_from_map", "resolve_source_by_chunk", "gap_note_for"]


def resolve_source_by_chunk(session: Session,
                            citations: list[Citation]) -> dict[str, tuple[str, int]]:
    """Resolve each chunk-based citation's ref → (source_id, ordinal), keyed by chunk-id string.

    The single DB read `build_sources` needs, split out so the coordinator (partitions.py) can carry
    a pre-resolved map across a partition boundary and reuse the SAME `build_sources_from_map`
    aggregation with NO session. Malformed refs are skipped. Pure reads."""
    chunk_ids: list[uuid.UUID] = []
    for c in citations:
        kind, _, rid = (c.ref or "").partition(":")
        if kind == "chunk" and rid:
            try:
                chunk_ids.append(uuid.UUID(rid))
            except ValueError:
                continue
    out: dict[str, tuple[str, int]] = {}
    if not chunk_ids:
        return out
    from stoa.models import Chunk
    for cid, sid, ordinal in session.execute(
        select(Chunk.id, Chunk.source_id, Chunk.ordinal).where(Chunk.id.in_(chunk_ids))
    ):
        out[str(cid)] = (str(sid), int(ordinal or 0))
    return out


def build_sources(session: Session, citations: list[Citation], *, public_origin: str = "") -> list[AnswerSource]:
    """Aggregate chunk-based citations into Source-keyed provenance entries, best-rank order.

    Thin session-backed wrapper: resolve the chunk→(source, ordinal) map from the DB (fail-open — any
    lookup error degrades to no sources, LOGGED, never raises), then delegate to the session-free
    `build_sources_from_map`. The map path is shared with the partition coordinator so there is ONE
    aggregation implementation, not two.

    Each returned AnswerSource carries the citation number(s) it backs, its Source id/title, its
    brain id/name, and — when `public_origin` is set — a server-built `stoa_url` deep-link to the
    exact source+passage. The URL is built from TRUSTED internal ids ONLY (build_source_url); a
    construction failure omits that ONE source's link (keeps the entry) and LOGS it — never a silent
    failure, never a blocked answer. Free-text labels (title/brain_name) are returned RAW here; the
    MCP boundary sanitizes them (like citations), the REST boundary passes them through.
    """
    try:
        source_by_chunk = resolve_source_by_chunk(session, citations)
    except Exception as exc:  # noqa: BLE001 — provenance must never sink an answer
        log.warning("build_sources: chunk→source lookup failed (%s); returning no sources",
                    type(exc).__name__)
        return []
    return build_sources_from_map(citations, source_by_chunk, public_origin=public_origin)


def build_sources_from_map(citations: list[Citation],
                           source_by_chunk: dict[str, tuple[str, int]], *,
                           public_origin: str = "") -> list[AnswerSource]:
    """Session-FREE aggregation of chunk-based citations into Source-keyed entries (best-rank order),
    using a PRE-RESOLVED `source_by_chunk` map (chunk-id str → (source-id str, ordinal)). This is the
    coordinator path: a partition resolves the map locally and hands it over, so the coordinator (or a
    remote-partition fuse) builds the identical `sources[]` with no DB. `build_sources` calls this
    after its own resolve, so the default single-tenant path is byte-identical."""
    order: list[str] = []
    by_source: dict[str, AnswerSource] = {}
    passage_by_source: dict[str, int] = {}
    for c in citations:
        kind, _, rid = (c.ref or "").partition(":")
        if kind != "chunk" or not rid:
            continue
        resolved = source_by_chunk.get(rid)
        if resolved is None:
            continue
        sid, ordinal = resolved
        if sid not in by_source:
            order.append(sid)
            by_source[sid] = AnswerSource(
                n=[], source_id=sid, source_title=c.source_title,
                brain_id=c.brain_id, brain_name=c.brain_name)
            passage_by_source[sid] = ordinal
        if c.n not in by_source[sid].n:
            by_source[sid].n.append(c.n)

    sources = [by_source[k] for k in order]
    if public_origin:
        _attach_urls(sources, passage_by_source, public_origin)
    return sources


def _attach_urls(sources: list[AnswerSource], passage_by_source: dict[str, int],
                 public_origin: str) -> None:
    """Fill stoa_url per source, fail-open PER source (a bad one omits its link + logs, others keep
    theirs). Imported lazily so the eval/CLI/no-origin path never loads the MCP deep-link module."""
    from stoa.mcp.deeplink import UnsafeSourceUrl, build_source_url
    for s in sources:
        try:
            s.stoa_url = build_source_url(
                public_origin=public_origin, brain_id=s.brain_id, source_id=s.source_id,
                passage=passage_by_source.get(s.source_id))
        except UnsafeSourceUrl as exc:
            # Never a silent failure: keep the citation, drop just this link, say why.
            log.warning("build_sources: omitting stoa_url for source %s (%s)", s.source_id, exc)
            s.stoa_url = ""


def gap_note_for(session: Session, brain_ids: list[uuid.UUID],
                 sources: list[AnswerSource]) -> str:
    """A confident-only trust signal about the coverage behind THIS answer. Returns "" unless
    a signal is high-confidence — a wrong gap-note erodes trust more than none, so we only flag:

      • CONFLICT — an active claim sourced from one of the CITED sources carries a `contradicts`
        link (the graph already detected the contradiction; we surface it). Takes precedence.
        → "Heads up: the sources here include conflicting/superseded claims…"
      • THIN — the answer rests on a single Source (genuine low-coverage signal).
        → "This answer draws on a single source…"

    Pure reads; fail-open (any error → ""). Cheap: one bounded query over the cited sources' claims.
    NOT a general validator — deliberately conservative (only signals we're confident about).
    """
    try:
        if not sources:
            return ""  # no cited sources → no confident coverage signal to give
        cited_source_ids: set[uuid.UUID] = set()
        for s in sources:
            try:
                cited_source_ids.add(uuid.UUID(s.source_id))
            except (ValueError, AttributeError):
                continue

        conflict = False
        if cited_source_ids and brain_ids:
            from stoa.models import Claim
            # Active claims whose evidence Source is in the CITED set AND that carry a contradiction
            # link (contradicts IS NOT NULL) — the graph's own conflict/supersession signal.
            row = session.execute(
                select(Claim.id).where(Claim.brain_id.in_(brain_ids))
                .where(Claim.source_id.in_(cited_source_ids))
                .where(Claim.status == "active")
                .where(Claim.contradicts.isnot(None))
                .limit(1)
            ).first()
            conflict = row is not None

        if conflict:
            return ("Heads up: the sources behind this answer include conflicting or superseded "
                    "claims — stoa's graph flagged a contradiction, so double-check which version "
                    "is current.")
        if len(cited_source_ids) == 1:
            return ("This answer draws on a single source — thin coverage; add more documents on "
                    "this topic for a fuller, cross-checked answer.")
        return ""
    except Exception as exc:  # noqa: BLE001 — a gap-note must never break an answer
        log.warning("gap_note_for: skipped (%s)", type(exc).__name__)
        return ""
