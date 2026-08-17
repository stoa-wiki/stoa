"""Favorites store: star/unstar a Library item (page/concept/source), keyed on the owner when
auth is on, else brain-scoped (none-mode: owner_id NULL). Pure DB helpers; the route resolves the
owner_id from the caller's identity and enforces brain authorization before calling in."""
from __future__ import annotations

import uuid

from sqlalchemy import and_, delete, select
from sqlalchemy.orm import Session

from stoa.models import Favorite

VALID_ITEM_TYPES = frozenset({"page", "concept", "source"})


def _owner_filter(owner_id: uuid.UUID | None):
    """Match rows for THIS owner: an authed identity matches its own owner_id; the none-mode local
    owner (owner_id None) matches the NULL-owner rows. Never lets one owner see another's stars."""
    return Favorite.owner_id == owner_id if owner_id is not None else Favorite.owner_id.is_(None)


def list_favorites(session: Session, owner_id: uuid.UUID | None,
                   brain_ids: list[uuid.UUID]) -> list[Favorite]:
    """The caller's favorites within the given (already-authorized) brains, newest-first."""
    if not brain_ids:
        return []
    return list(session.execute(
        select(Favorite).where(_owner_filter(owner_id))
        .where(Favorite.brain_id.in_(brain_ids))
        .order_by(Favorite.created_at.desc())).scalars())


def is_favorite(session: Session, owner_id: uuid.UUID | None, brain_id: uuid.UUID,
                item_type: str, item_ref: str) -> bool:
    return session.execute(
        select(Favorite.id).where(_owner_filter(owner_id))
        .where(Favorite.brain_id == brain_id)
        .where(Favorite.item_type == item_type)
        .where(Favorite.item_ref == item_ref).limit(1)).first() is not None


def toggle_favorite(session: Session, owner_id: uuid.UUID | None, brain_id: uuid.UUID,
                    item_type: str, item_ref: str) -> bool:
    """Idempotent star/unstar: if the item is already starred, remove it (returns False = now
    un-favorited); else insert it (returns True = now favorited). Raises ValueError on an unknown
    item_type (the route surfaces a clean 400). The partial unique indexes back the idempotency."""
    if item_type not in VALID_ITEM_TYPES:
        raise ValueError(f"unknown item_type {item_type!r}")
    existing = session.execute(
        select(Favorite).where(_owner_filter(owner_id))
        .where(Favorite.brain_id == brain_id)
        .where(Favorite.item_type == item_type)
        .where(Favorite.item_ref == item_ref)).scalars().first()
    if existing is not None:
        session.delete(existing)
        return False
    session.add(Favorite(owner_id=owner_id, brain_id=brain_id,
                         item_type=item_type, item_ref=item_ref))
    return True
