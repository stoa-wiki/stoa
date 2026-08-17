"""Unified Library search: one lexical query across page titles + concept/entity names
(Node) + source titles (Source), type-delineated + brain-scoped. Reuses Postgres full-text search
(the same `websearch_to_tsquery` input-safe parser the chunk lexical arm uses) over the small
title/name text, with a case-insensitive ILIKE fallback so a short/stopword query (e.g. "AI") that
`websearch_to_tsquery` reduces to nothing still matches. Fail-open PER surface: if the concept or
source query errors, results degrade to what did work (page-only at worst) rather than 500ing.

Pages have no stored title column — the title is the first `# ` heading, else the filename stem — so
we match over the page body (which contains the heading) + path, and derive the display title the
same way routes/pages._title does. Chunk-level FTS (`lexical.py`) is deliberately NOT reused here:
this is a TITLE/NAME index, a different grain; the shared piece is the input-safe tsquery parser.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import String, Text, cast, func, or_, select
from sqlalchemy.orm import Session

from stoa.models import Node, Page, Source

log = logging.getLogger(__name__)

__all__ = ["LibraryHit", "search_library"]


@dataclass
class LibraryHit:
    type: str          # "page" | "concept" | "source"
    ref: str           # page path | Node id (str) | Source id (str) — the item's stable handle
    title: str         # display label
    brain_id: str
    subtitle: str = ""  # optional secondary label (node type / source status / page kind)


def _title_for_page(path: str, body: str) -> str:
    for line in (body or "").splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    stem = path.rsplit("/", 1)[-1]
    return stem[:-3] if stem.endswith(".md") else stem


def _tsquery(query: str):
    """The input-safe OR-of-terms tsquery (mirrors lexical.py): websearch parse, then rewrite the
    AND `&` operators to `|` so any-term matches a short title."""
    websearch = func.websearch_to_tsquery("english", query)
    from sqlalchemy.dialects.postgresql import TSQUERY
    return cast(func.replace(cast(websearch, Text), "&", "|"), TSQUERY)


def _ilike(query: str) -> str:
    # Escape LIKE wildcards in the user's text so "%"/"_" are literal, then substring-match.
    esc = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{esc}%"


def search_library(session: Session, brain_ids: list[uuid.UUID], query: str,
                   *, limit: int = 20) -> list[LibraryHit]:
    """Type-delineated lexical results across pages/concepts/sources, scoped to `brain_ids`.
    Empty query or no brains → []. Each surface is queried independently + fail-open so one failing
    arm can't sink the others (resiliency): a concept/source arm error logs + yields nothing, and
    search degrades to page-only if the FTS path errors."""
    q = (query or "").strip()
    if not q or not brain_ids:
        return []
    tsq = None
    try:
        tsq = _tsquery(q)
    except Exception as exc:  # noqa: BLE001 — parse issues must never 500 search
        log.warning("search_library: tsquery build failed (%s); ILIKE-only", type(exc).__name__)
    like = _ilike(q)
    hits: list[LibraryHit] = []
    hits += _search_pages(session, brain_ids, tsq, like, limit)
    hits += _search_concepts(session, brain_ids, tsq, like, limit)
    hits += _search_sources(session, brain_ids, tsq, like, limit)
    return hits


def _match(col_ts, tsq, col_like, like):
    """A FTS-or-ILIKE predicate over one text column (OR so a stopword-only query still matches)."""
    ilike_pred = col_like.ilike(like, escape="\\")
    if tsq is None:
        return ilike_pred
    return or_(func.to_tsvector("english", col_ts).op("@@")(tsq), ilike_pred)


def _search_pages(session, brain_ids, tsq, like, limit) -> list[LibraryHit]:
    try:
        # Match over body (holds the # heading) + path; derive the title like routes/pages._title.
        stmt = (select(Page.path, Page.body, Page.kind, Page.brain_id)
                .where(Page.brain_id.in_(brain_ids))
                .where(or_(_match(Page.body, tsq, Page.body, like),
                           Page.path.ilike(like, escape="\\")))
                .limit(limit))
        return [LibraryHit(type="page", ref=path, title=_title_for_page(path, body),
                           brain_id=str(bid), subtitle=kind or "page")
                for path, body, kind, bid in session.execute(stmt)]
    except Exception as exc:  # noqa: BLE001 — page arm is the base; log + degrade to empty
        log.warning("search_library: page arm failed (%s)", type(exc).__name__)
        return []


def _search_concepts(session, brain_ids, tsq, like, limit) -> list[LibraryHit]:
    try:
        stmt = (select(Node.id, Node.name, Node.type, Node.brain_id)
                .where(Node.brain_id.in_(brain_ids))
                .where(_match(Node.name, tsq, Node.name, like))
                .limit(limit))
        return [LibraryHit(type="concept", ref=str(nid), title=name, brain_id=str(bid),
                           subtitle=ntype or "entity")
                for nid, name, ntype, bid in session.execute(stmt)]
    except Exception as exc:  # noqa: BLE001 — degrade: concepts drop out, others survive
        log.warning("search_library: concept arm failed (%s)", type(exc).__name__)
        return []


def _search_sources(session, brain_ids, tsq, like, limit) -> list[LibraryHit]:
    try:
        stmt = (select(Source.id, Source.title, Source.status, Source.brain_id)
                .where(Source.brain_id.in_(brain_ids))
                .where(_match(Source.title, tsq, Source.title, like))
                .limit(limit))
        return [LibraryHit(type="source", ref=str(sid), title=title or "(untitled)",
                           brain_id=str(bid), subtitle=status or "")
                for sid, title, status, bid in session.execute(stmt)]
    except Exception as exc:  # noqa: BLE001 — degrade: sources drop out, others survive
        log.warning("search_library: source arm failed (%s)", type(exc).__name__)
        return []
