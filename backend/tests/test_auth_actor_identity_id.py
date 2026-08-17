"""Focused DB-backed tests for the shared server-derived actor-id helper (stoa.auth.deps.

actor_identity_id). It is the ONE place both the /ask query-log attribution and the maintenance
curate-event attribution derive WHO acted — from the authenticated identity, never a request param.
Non-raising by contract (an attribution stamp, not an auth wall)."""
from __future__ import annotations

from stoa.auth.deps import actor_identity_id
from stoa.auth.identity import Identity, resolve_none
from stoa.models import Identity as IdentityRow


def test_none_mode_returns_none(db_session):
    # none-mode implicit owner has no real actor → NULL (keeps single-user byte-identical).
    assert actor_identity_id(db_session, resolve_none()) is None


def test_persisted_identity_returns_its_row_id(db_session):
    # A resolved non-none caller whose subject maps to a persisted identities row → that row's id.
    row = IdentityRow(subject="oidc|alice", email="alice@x.io", display_name="Alice")
    db_session.add(row); db_session.flush()
    ident = Identity(subject="oidc|alice", email="alice@x.io", is_owner=True, source="oidc")
    assert actor_identity_id(db_session, ident) == row.id


def test_unresolvable_non_none_returns_none(db_session):
    # A non-none identity with no persisted row → None (never raises, never a wrong actor).
    ident = Identity(subject="oidc|ghost", email="ghost@x.io", is_owner=True, source="oidc")
    assert actor_identity_id(db_session, ident) is None
