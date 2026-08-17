"""PURE-LOGIC unit tests for authorize_brain_owner (no Postgres needed).

These exercise the decision branches of the per-brain owner check directly with lightweight stubs for
the session (session.get(Brain,...) + get_identity_by_subject), so they RUN without a live DB (the
route-level tests in test_api_auto_write_owner_residual.py need Postgres — they're flagged for a Docker
run). The branch logic here IS the load-bearing owner-check fix: owner passes, write-grantee is 403'd,
none-mode implicit owner passes, an unresolvable non-none identity fail-closes 401.
"""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from stoa.auth.deps import authorize_brain_owner
from stoa.auth.identity import Identity


class _FakeBrain:
    def __init__(self, owner_id):
        self.owner_id = owner_id


class _FakeIdentityRow:
    def __init__(self, id):
        self.id = id


class _FakeSession:
    """Minimal stand-in: session.get(Brain, bid) → the brain; the module-level get_identity_by_subject
    is monkeypatched to return the caller's row."""
    def __init__(self, brain):
        self._brain = brain

    def get(self, model, ident):
        return self._brain


OWNER_ID = uuid.uuid4()
OTHER_ID = uuid.uuid4()
BID = uuid.uuid4()


def _patch_subject_row(monkeypatch, row):
    # authorize_brain_owner imports get_identity_by_subject from stoa.repository_auth inside the fn.
    monkeypatch.setattr("stoa.repository_auth.get_identity_by_subject", lambda session, subject: row)


def test_true_owner_passes(monkeypatch):
    _patch_subject_row(monkeypatch, _FakeIdentityRow(OWNER_ID))
    ident = Identity(subject="oidc|owner", email="o@x.io", is_owner=True, source="oidc")
    # brain owned by the caller → no raise.
    authorize_brain_owner(_FakeSession(_FakeBrain(OWNER_ID)), None, ident, BID)


def test_write_grantee_non_owner_403(monkeypatch):
    _patch_subject_row(monkeypatch, _FakeIdentityRow(OTHER_ID))
    ident = Identity(subject="oidc|grantee", email="g@x.io", is_owner=True, source="oidc")
    # brain owned by OWNER_ID, caller is OTHER_ID (a write-grantee / instance-owner) → 403.
    with pytest.raises(HTTPException) as exc:
        authorize_brain_owner(_FakeSession(_FakeBrain(OWNER_ID)), None, ident, BID)
    assert exc.value.status_code == 403


def test_none_mode_implicit_owner_passes_on_null_owner_brain():
    ident = Identity(subject="", email="", is_owner=True, source="none")
    # none-mode implicit owner owns the NULL-owner brains → no raise (byte-identical single-user).
    authorize_brain_owner(_FakeSession(_FakeBrain(None)), None, ident, BID)


def test_unresolvable_non_none_identity_401(monkeypatch):
    _patch_subject_row(monkeypatch, None)  # no persisted row for this subject
    ident = Identity(subject="oidc|ghost", email="ghost@x.io", is_owner=True, source="oidc")
    with pytest.raises(HTTPException) as exc:
        authorize_brain_owner(_FakeSession(_FakeBrain(OWNER_ID)), None, ident, BID)
    assert exc.value.status_code == 401


def test_missing_brain_404(monkeypatch):
    _patch_subject_row(monkeypatch, _FakeIdentityRow(OWNER_ID))
    ident = Identity(subject="oidc|owner", email="o@x.io", is_owner=True, source="oidc")
    with pytest.raises(HTTPException) as exc:
        authorize_brain_owner(_FakeSession(None), None, ident, BID)  # session.get → None
    assert exc.value.status_code == 404


# ---------------------------------------------------------------- is_brain_owner (non-raising)
# The models-share gate (put_brain_models) needs a boolean "is the caller the owner?" answer that
# NEVER raises (it decides ALLOW vs the models_shared check, not an auth wall). is_brain_owner mirrors
# authorize_brain_owner's resolution EXACTLY but returns True/False instead of raising 403/401/404.
from stoa.auth.deps import is_brain_owner  # noqa: E402


def test_is_brain_owner_true_for_true_owner(monkeypatch):
    _patch_subject_row(monkeypatch, _FakeIdentityRow(OWNER_ID))
    ident = Identity(subject="oidc|owner", email="o@x.io", is_owner=True, source="oidc")
    assert is_brain_owner(_FakeSession(_FakeBrain(OWNER_ID)), None, ident, BID) is True


def test_is_brain_owner_false_for_write_grantee(monkeypatch):
    _patch_subject_row(monkeypatch, _FakeIdentityRow(OTHER_ID))
    ident = Identity(subject="oidc|grantee", email="g@x.io", is_owner=True, source="oidc")
    # brain owned by OWNER_ID, caller is OTHER_ID (a write-grantee) → NOT owner (False, no raise).
    assert is_brain_owner(_FakeSession(_FakeBrain(OWNER_ID)), None, ident, BID) is False


def test_is_brain_owner_true_for_none_mode_implicit_owner_on_null_owner_brain():
    ident = Identity(subject="", email="", is_owner=True, source="none")
    # none-mode implicit owner owns the NULL-owner brains → True (byte-identical single-user).
    assert is_brain_owner(_FakeSession(_FakeBrain(None)), None, ident, BID) is True


def test_is_brain_owner_false_for_none_mode_on_an_owned_brain():
    ident = Identity(subject="", email="", is_owner=True, source="none")
    # none-mode caller on a brain owned by a REAL identity → NOT the implicit owner (False).
    assert is_brain_owner(_FakeSession(_FakeBrain(OWNER_ID)), None, ident, BID) is False


def test_is_brain_owner_false_for_unresolvable_non_none(monkeypatch):
    _patch_subject_row(monkeypatch, None)  # no persisted row for this subject
    ident = Identity(subject="oidc|ghost", email="ghost@x.io", is_owner=True, source="oidc")
    # An unresolvable non-none identity is NOT owner (False — never raises, unlike authorize_brain_owner).
    assert is_brain_owner(_FakeSession(_FakeBrain(OWNER_ID)), None, ident, BID) is False


def test_is_brain_owner_false_for_missing_brain(monkeypatch):
    _patch_subject_row(monkeypatch, _FakeIdentityRow(OWNER_ID))
    ident = Identity(subject="oidc|owner", email="o@x.io", is_owner=True, source="oidc")
    # brain not found (session.get → None) → NOT owner (False, no raise).
    assert is_brain_owner(_FakeSession(None), None, ident, BID) is False
