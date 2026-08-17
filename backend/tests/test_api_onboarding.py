"""Onboarding-state endpoint: GET/POST /api/onboarding.

Server-side "first-run walkthrough finished" flag so it survives a localStorage clear / new browser /
new device (the exact UX bug this targets). Two storage homes, one contract:
  - auth OFF (none-mode) → InstanceSettings.onboarding_completed (one user per instance).
  - auth ON  (oidc/proxy) → the caller's Identity.onboarding_completed (follows the person).
These tests pin the none-mode contract (the default OSS path) end-to-end against a real DB; the
Identity path is covered by the repository-level test below.
"""
from __future__ import annotations

import uuid


def test_onboarding_defaults_incomplete(client_db):
    r = client_db.get("/onboarding")
    assert r.status_code == 200
    assert r.json() == {"completed": False}


def test_onboarding_post_persists_completed_none_mode(client_db):
    # Mark complete via the endpoint…
    r = client_db.post("/onboarding", json={"completed": True})
    assert r.status_code == 200
    assert r.json() == {"completed": True}
    # …and it survives (server-side): a fresh GET reads it back, and the InstanceSettings row carries it.
    assert client_db.get("/onboarding").json() == {"completed": True}
    from stoa.models import InstanceSettings
    s = client_db._stoa_session_factory()
    row = s.get(InstanceSettings, 1)
    assert row is not None and row.onboarding_completed is True
    s.close()


def test_onboarding_post_can_reset(client_db):
    client_db.post("/onboarding", json={"completed": True})
    r = client_db.post("/onboarding", json={"completed": False})
    assert r.status_code == 200
    assert r.json() == {"completed": False}
    assert client_db.get("/onboarding").json() == {"completed": False}


def test_onboarding_identity_flag_roundtrip(db_session):
    """The per-person (auth-on) home: Identity.onboarding_completed persists + defaults false."""
    from stoa.models import Identity as IdentityRow

    row = IdentityRow(subject=f"oidc|{uuid.uuid4()}", email="a@b.co", is_owner=True)
    db_session.add(row)
    db_session.flush()
    assert row.onboarding_completed is False
    row.onboarding_completed = True
    db_session.flush()
    db_session.refresh(row)
    assert row.onboarding_completed is True
