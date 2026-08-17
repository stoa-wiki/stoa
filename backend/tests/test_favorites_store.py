"""repository_favorites unit tests — none-mode (owner_id NULL) + per-owner idempotency + scoping."""
from __future__ import annotations

import uuid

import pytest

from stoa.models import Brain, Identity as IdentityRow
from stoa.repository_favorites import is_favorite, list_favorites, toggle_favorite


def _brain(session, name="B", owner_id=None):
    b = Brain(name=name, owner_id=owner_id); session.add(b); session.flush()
    return b


def test_toggle_none_mode_idempotent(db_session):
    b = _brain(db_session)
    ref = str(uuid.uuid4())
    assert toggle_favorite(db_session, None, b.id, "source", ref) is True
    db_session.flush()
    assert is_favorite(db_session, None, b.id, "source", ref) is True
    # toggling again removes it
    assert toggle_favorite(db_session, None, b.id, "source", ref) is False
    db_session.flush()
    assert is_favorite(db_session, None, b.id, "source", ref) is False


def test_none_mode_no_duplicate_row(db_session):
    # The partial unique index (owner_id IS NULL) blocks a duplicate star of the same item.
    from sqlalchemy import select, func
    from stoa.models import Favorite
    b = _brain(db_session)
    ref = "entities/x.md"
    toggle_favorite(db_session, None, b.id, "page", ref); db_session.flush()
    # a second insert of the same (NULL owner, brain, type, ref) must violate the partial unique idx
    db_session.add(Favorite(owner_id=None, brain_id=b.id, item_type="page", item_ref=ref))
    with pytest.raises(Exception):
        db_session.flush()
    db_session.rollback()


def test_per_owner_isolation(db_session):
    o1 = IdentityRow(subject="s1", email="a@x", is_owner=True)
    o2 = IdentityRow(subject="s2", email="b@x", is_owner=False)
    db_session.add_all([o1, o2]); db_session.flush()
    b = _brain(db_session, owner_id=o1.id)
    ref = str(uuid.uuid4())
    toggle_favorite(db_session, o1.id, b.id, "concept", ref); db_session.flush()
    # o2 doesn't see o1's star; o1 does.
    assert is_favorite(db_session, o1.id, b.id, "concept", ref) is True
    assert is_favorite(db_session, o2.id, b.id, "concept", ref) is False
    assert [f.item_ref for f in list_favorites(db_session, o1.id, [b.id])] == [ref]
    assert list_favorites(db_session, o2.id, [b.id]) == []


def test_unknown_item_type_raises(db_session):
    b = _brain(db_session)
    with pytest.raises(ValueError):
        toggle_favorite(db_session, None, b.id, "widget", "x")


def test_list_scoped_to_given_brains(db_session):
    b1 = _brain(db_session, "one"); b2 = _brain(db_session, "two")
    toggle_favorite(db_session, None, b1.id, "source", "r1"); db_session.flush()
    toggle_favorite(db_session, None, b2.id, "source", "r2"); db_session.flush()
    refs = {f.item_ref for f in list_favorites(db_session, None, [b1.id])}
    assert refs == {"r1"}
