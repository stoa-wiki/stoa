"""Library search + favorites routes. Brain-scoped: every endpoint authorizes the caller for
the path `{brain_id}` via require_brain (404 for a brain the caller can't see), so results + stars
never cross a tenant boundary. Search is lexical (retrieval.library) + fail-open; favorites toggle
is idempotent (repository_favorites)."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from stoa.api.deps import get_session
from stoa.api.schemas import (
    AddedByOut, FavoriteItemOut, FavoriteOut, FavoriteToggleRequest, LibraryHitOut, LibrarySearchOut,
    SourceSummaryOut,
)
from stoa.auth.deps import current_identity, require_brain
from stoa.auth.identity import Identity
from stoa.models import Claim, Identity as IdentityModel, Node, Page, Source
from stoa.repository_favorites import list_favorites, toggle_favorite
from stoa.retrieval.library import search_library

router = APIRouter()


def _owner_id_for(session: Session, ident: Identity):
    """Persisted identity row id for the caller (None only for the none-mode implicit owner);
    fail-closed 401 if a non-none caller has no row (mirrors brains._owner_id_for)."""
    if ident.source == "none":
        return None
    from stoa.repository_auth import get_identity_by_subject
    row = get_identity_by_subject(session, ident.subject)
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Identity could not be resolved.",
                            headers={"WWW-Authenticate": "Bearer"})
    return row.id


@router.get("/brains/{brain_id}/search", response_model=LibrarySearchOut)
def search(q: str = Query("", description="the lexical search query"),
           limit: int = Query(20, ge=1, le=100),
           bid: uuid.UUID = Depends(require_brain("read")),
           session: Session = Depends(get_session),
           ident: Identity = Depends(current_identity)) -> LibrarySearchOut:
    """Unified lexical search across page titles + concept/entity names + source titles in ONE brain,
    type-delineated. Each result is flagged `favorite` if the caller has it starred. Fail-open: an
    empty query returns no results; a failing FTS arm degrades (page-only at worst)."""
    hits = search_library(session, [bid], q, limit=limit)
    owner_id = _owner_id_for(session, ident)
    starred = {(f.item_type, f.item_ref) for f in list_favorites(session, owner_id, [bid])}
    return LibrarySearchOut(query=q, results=[
        LibraryHitOut(type=h.type, ref=h.ref, title=h.title, brain_id=h.brain_id,
                      subtitle=h.subtitle, favorite=(h.type, h.ref) in starred)
        for h in hits])


@router.get("/brains/{brain_id}/favorites", response_model=list[FavoriteItemOut])
def list_brain_favorites(bid: uuid.UUID = Depends(require_brain("read")),
                         session: Session = Depends(get_session),
                         ident: Identity = Depends(current_identity)) -> list[FavoriteItemOut]:
    """The caller's starred items in this brain, newest-first. Titles are resolved best-effort from
    the live item so the shelf is renderable; a since-deleted item still lists (ref as title)."""
    owner_id = _owner_id_for(session, ident)
    favs = list_favorites(session, owner_id, [bid])
    return [_favorite_out(session, bid, f.item_type, f.item_ref) for f in favs]


@router.post("/brains/{brain_id}/favorites", response_model=FavoriteOut)
def toggle(body: FavoriteToggleRequest,
           bid: uuid.UUID = Depends(require_brain("read")),
           session: Session = Depends(get_session),
           ident: Identity = Depends(current_identity)) -> FavoriteOut:
    """Star/unstar an item in this brain (idempotent). Returns the new state. A read grant is enough
    to bookmark — a favorite is the caller's own private marker, not a write to the brain."""
    owner_id = _owner_id_for(session, ident)
    try:
        now_fav = toggle_favorite(session, owner_id, bid, body.item_type, body.item_ref)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    session.flush()
    return FavoriteOut(item_type=body.item_type, item_ref=body.item_ref,
                       brain_id=str(bid), favorite=now_fav)


_GENRE_CATEGORY = {
    "transcript": "Meetings & Transcripts", "email": "Email", "spec": "Specs & Docs",
    "summary": "Summaries", "narrative": "Articles & Notes", "chat": "Chats",
    "reference": "Reference", "other": "Other",
}


@router.get("/brains/{brain_id}/sources", response_model=list[SourceSummaryOut])
def list_sources_catalog(bid: uuid.UUID = Depends(require_brain("read")),
                         session: Session = Depends(get_session)) -> list[SourceSummaryOut]:
    """Committed sources (status='ingested') for the Sources browser + tree + 'Recently added'.
    category = a friendly label from the inferred genre (content_type); no DB column. added_by =
    the uploader identity ({id,name}) or null (none-mode/solo/pre-existing). Ordered newest-first
    by ingested_at (Source has no created_at column — see stoa.models.Source)."""
    srcs = session.execute(
        select(Source).where(Source.brain_id == bid, Source.status == "ingested")
        .order_by(desc(Source.ingested_at))
    ).scalars().all()
    if not srcs:
        return []
    ids = [s.id for s in srcs]
    claim_counts = dict(session.execute(
        select(Claim.source_id, func.count(Claim.id)).where(Claim.source_id.in_(ids)).group_by(Claim.source_id)
    ).all())
    node_counts = dict(session.execute(
        select(Claim.source_id, func.count(func.distinct(Claim.node_id)))
        .where(Claim.source_id.in_(ids)).group_by(Claim.source_id)
    ).all())
    who_ids = {s.added_by_id for s in srcs if s.added_by_id}
    who = ({i.id: i for i in session.execute(
        select(IdentityModel).where(IdentityModel.id.in_(who_ids))).scalars()} if who_ids else {})
    out = []
    for s in srcs:
        ident = who.get(s.added_by_id) if s.added_by_id else None
        # Privacy: never leak a raw uploader email as the attribution name — fall back to a generic
        # "member" when there's no display_name (a read-only grantee shouldn't see the email).
        name = ((getattr(ident, "display_name", None) or "member") if ident else None)
        out.append(SourceSummaryOut(
            id=str(s.id), title=s.title,
            category=_GENRE_CATEGORY.get(s.content_type or "", "Other"),
            content_type=s.content_type or "", added_at=s.ingested_at,
            concept_count=int(node_counts.get(s.id, 0)), claim_count=int(claim_counts.get(s.id, 0)),
            snippet=(s.description or "")[:200],
            added_by=AddedByOut(id=str(ident.id), name=name) if ident else None))
    return out


def _favorite_out(session: Session, brain_id: uuid.UUID, item_type: str,
                  item_ref: str) -> FavoriteItemOut:
    """Resolve a stored favorite → a renderable shelf entry, best-effort (never a broken row)."""
    title, subtitle = item_ref, ""
    try:
        if item_type == "page":
            page = session.execute(
                Page.__table__.select().where(Page.brain_id == brain_id).where(Page.path == item_ref)
            ).first()
            if page is not None:
                from stoa.retrieval.library import _title_for_page
                title = _title_for_page(page.path, page.body); subtitle = page.kind or "page"
        elif item_type == "concept":
            node = session.get(Node, uuid.UUID(item_ref))
            if node is not None and node.brain_id == brain_id:
                title = node.name; subtitle = node.type or "entity"
        elif item_type == "source":
            src = session.get(Source, uuid.UUID(item_ref))
            if src is not None and src.brain_id == brain_id:
                title = src.title or "(untitled)"; subtitle = src.status or ""
    except Exception:  # noqa: BLE001 — a resolve miss (bad uuid, deleted row) must never break the shelf
        pass
    return FavoriteItemOut(item_type=item_type, item_ref=item_ref, brain_id=str(brain_id),
                           title=title, subtitle=subtitle)
