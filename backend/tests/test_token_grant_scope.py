"""Access-based PAT scope ceiling + cascade-revoke on access removal (W9).

Model (industry-mainstream, GitHub fine-grained PATs): a token can NEVER grant more access than the
caller already has on a brain, and it becomes inactive if the caller loses that access. Two guards:

  1. POST /auth/tokens caps a brain-scoped token's scope by the caller's effective grant role on that
     brain (read-grantee cannot mint a WRITE token for a brain they only read), and a caller cannot
     scope a token to a brain they can't see. This must hold for the SESSION-COOKIE caller too — the
     pre-existing bearer-amplification gate only fires when a bearer is presented, so a browser owner/
     grantee slipped past it entirely.
  2. DELETE /auth/brains/{id}/grants/{identity} cascade-revokes that identity's tokens scoped to that
     brain (losing access disables the tokens that reached it), leaving other-brain / unscoped tokens
     untouched.
"""

import uuid

from stoa.api import deps
from stoa.auth.deps import current_identity
from stoa.auth.identity import Identity as IdentityVO
from stoa.models import ApiToken, Brain, BrainGrant, Identity as IdentityRow


def _oidc(monkeypatch):
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)


def _restore_none(monkeypatch):
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def _as(client_db, subject, email):
    """Route current_identity to this (cookie-session) caller — carries NO bearer, exactly like the
    browser web session, so the bearer-amplification gate is skipped and only the new grant ceiling
    can stop an over-scoped mint."""
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: IdentityVO(
        subject=subject, email=email, source="oidc")


def _seed(client_db):
    """owner (owns `brain`), a read-grantee, a write-grantee, and a stranger with no grant."""
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject="oidc|owner", email="owner@x.io", is_owner=True)
    reader = IdentityRow(subject="oidc|reader", email="reader@x.io")
    writer = IdentityRow(subject="oidc|writer", email="writer@x.io")
    stranger = IdentityRow(subject="oidc|stranger", email="stranger@x.io")
    s.add_all([owner, reader, writer, stranger]); s.flush()
    brain = Brain(name="shared", owner_id=owner.id); s.add(brain); s.flush()
    s.add(BrainGrant(brain_id=brain.id, identity_id=reader.id, role="read"))
    s.add(BrainGrant(brain_id=brain.id, identity_id=writer.id, role="write"))
    s.commit()
    ids = {"owner": owner.subject, "reader": reader.subject, "writer": writer.subject,
           "stranger": stranger.subject, "brain": str(brain.id),
           "reader_id": reader.id, "writer_id": writer.id, "brain_id": brain.id}
    s.close()
    return ids


# --- W9.1: the vulnerability — a read-grantee mints a WRITE token via the cookie session -----------

def test_read_grantee_cannot_mint_write_pat_via_cookie(client_db, monkeypatch):
    _oidc(monkeypatch)
    ids = _seed(client_db)
    _as(client_db, ids["reader"], "reader@x.io")
    r = client_db.post("/auth/tokens",
                       json={"name": "esc", "scope": "write", "brain_scope": ids["brain"]})
    assert r.status_code == 403
    assert "more access" in r.json()["detail"].lower()
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    _restore_none(monkeypatch)


# --- W9.3: companions — the model's allowed paths still work --------------------------------------

def test_write_grantee_can_mint_write_pat(client_db, monkeypatch):
    _oidc(monkeypatch)
    ids = _seed(client_db)
    _as(client_db, ids["writer"], "writer@x.io")
    r = client_db.post("/auth/tokens",
                       json={"name": "ok", "scope": "write", "brain_scope": ids["brain"]})
    assert r.status_code == 201 and r.json()["scope"] == "write"
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    _restore_none(monkeypatch)


def test_owner_can_mint_write_pat(client_db, monkeypatch):
    _oidc(monkeypatch)
    ids = _seed(client_db)
    _as(client_db, ids["owner"], "owner@x.io")
    r = client_db.post("/auth/tokens",
                       json={"name": "ok", "scope": "write", "brain_scope": ids["brain"]})
    assert r.status_code == 201
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    _restore_none(monkeypatch)


def test_read_grantee_can_still_mint_read_pat(client_db, monkeypatch):
    _oidc(monkeypatch)
    ids = _seed(client_db)
    _as(client_db, ids["reader"], "reader@x.io")
    r = client_db.post("/auth/tokens",
                       json={"name": "ro", "scope": "read", "brain_scope": ids["brain"]})
    assert r.status_code == 201 and r.json()["scope"] == "read"
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    _restore_none(monkeypatch)


def test_scoping_to_invisible_brain_forbidden(client_db, monkeypatch):
    # A brain the caller can neither own nor was granted → they can't even name it as a scope.
    _oidc(monkeypatch)
    ids = _seed(client_db)
    _as(client_db, ids["stranger"], "stranger@x.io")
    r = client_db.post("/auth/tokens",
                       json={"name": "peek", "scope": "read", "brain_scope": ids["brain"]})
    assert r.status_code == 403
    # A totally random brain UUID nobody owns is equally invisible.
    r2 = client_db.post("/auth/tokens",
                        json={"name": "peek", "scope": "read", "brain_scope": str(uuid.uuid4())})
    assert r2.status_code == 403
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    _restore_none(monkeypatch)


def test_unscoped_write_unchanged(client_db, monkeypatch):
    # brain_scope=None means "all my brains" — the ceiling is per-brain, so an unscoped write mint is
    # unchanged (authorize_brain still enforces write per-brain at request time).
    _oidc(monkeypatch)
    ids = _seed(client_db)
    _as(client_db, ids["reader"], "reader@x.io")
    r = client_db.post("/auth/tokens", json={"name": "all", "scope": "write", "brain_scope": None})
    assert r.status_code == 201
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    _restore_none(monkeypatch)


def test_none_mode_scope_ceiling_no_regression(client_db):
    # none-mode has no identity/grants concept (implicit owner, NULL-owner brains). A brain-scoped
    # write mint must stay a clean 201 — the new ceiling must not fire there.
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="stoa:implicit-owner", email="", is_owner=True); s.add(me); s.flush()
    brain = Brain(name="local", owner_id=None); s.add(brain); s.commit()
    bid = str(brain.id); s.close()
    r = client_db.post("/auth/tokens",
                       json={"name": "local", "scope": "write", "brain_scope": bid})
    assert r.status_code == 201


# --- W9.4/5: cascade-revoke on access removal ------------------------------------------------------

def test_revoke_grant_cascades_to_brain_scoped_tokens(client_db, monkeypatch):
    _oidc(monkeypatch)
    ids = _seed(client_db)
    from stoa.auth.tokens import mint_token
    s = client_db._stoa_session_factory()
    # the writer mints THREE tokens: one scoped to the shared brain, one to another brain, one unscoped
    other = Brain(name="other", owner_id=ids["writer_id"]); s.add(other); s.flush()
    _, t_here = mint_token(s, ids["writer_id"], name="here", scope="write", brain_scope=ids["brain_id"])
    _, t_other = mint_token(s, ids["writer_id"], name="other", scope="write", brain_scope=other.id)
    _, t_all = mint_token(s, ids["writer_id"], name="all", scope="write", brain_scope=None)
    s.commit()
    here_id, other_id, all_id = t_here.id, t_other.id, t_all.id
    s.close()
    # the OWNER revokes the writer's grant on the shared brain
    _as(client_db, ids["owner"], "owner@x.io")
    r = client_db.delete(f"/auth/brains/{ids['brain']}/grants/{ids['writer_id']}")
    assert r.status_code == 200
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    # the token scoped to THAT brain is now revoked; the other-brain + unscoped tokens are untouched
    s = client_db._stoa_session_factory()
    assert s.get(ApiToken, here_id).revoked_at is not None
    assert s.get(ApiToken, other_id).revoked_at is None
    assert s.get(ApiToken, all_id).revoked_at is None
    s.close()
    _restore_none(monkeypatch)


# --- W10.6: the grants list carries human-readable identity fields --------------------------------

def test_grants_list_includes_display_name_and_email(client_db, monkeypatch):
    _oidc(monkeypatch)
    ids = _seed(client_db)
    # give the reader a display_name so the UI can show a friendly tag, not a raw UUID
    s = client_db._stoa_session_factory()
    r = s.get(IdentityRow, ids["reader_id"]); r.display_name = "Reader Person"; s.commit(); s.close()
    _as(client_db, ids["owner"], "owner@x.io")
    rows = client_db.get(f"/auth/brains/{ids['brain']}/grants").json()
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    by_id = {row["identity_id"]: row for row in rows}
    reader = by_id[str(ids["reader_id"])]
    assert reader["role"] == "read"
    assert reader["display_name"] == "Reader Person"
    assert reader["email"] == "reader@x.io"
    # every row carries the four fields (a pending-invite identity may have "" for name/email)
    assert all({"identity_id", "role", "display_name", "email"} <= set(row) for row in rows)
    _restore_none(monkeypatch)


# --- Red-team probes (adversarial; MUST stay green — a regression here re-opens the hole) ----------

def test_redteam_read_grantee_write_mint_over_bearer(client_db, monkeypatch):
    """(a)+(e) over the REAL bearer path (not a cookie/override): a read-grantee presents their own
    read PAT and tries to mint a WRITE PAT for the brain they only read. The new ceiling fires (403)
    — AND the pre-existing amplification gate is intact (a read bearer can't mint write regardless of
    brain). Either fence alone is enough; both must deny."""
    _oidc(monkeypatch)
    ids = _seed(client_db)
    from stoa.auth.tokens import mint_token
    s = client_db._stoa_session_factory()
    raw, _ = mint_token(s, ids["reader_id"], name="ro", scope="read"); s.commit(); s.close()
    hdr = {"Authorization": f"Bearer {raw}"}
    r = client_db.post("/auth/tokens", headers=hdr,
                       json={"name": "esc", "scope": "write", "brain_scope": ids["brain"]})
    assert r.status_code == 403
    _restore_none(monkeypatch)


def test_redteam_write_grantee_bearer_confined_cannot_cross_to_other_brain(client_db, monkeypatch):
    """(c)+(e): a write-grantee presents a bearer PAT SCOPED to the shared brain and tries to mint a
    token scoped to a DIFFERENT brain they don't hold write on. The amplification gate's brain
    confinement denies it (a brain-scoped token can only mint tokens confined to its own brain)."""
    _oidc(monkeypatch)
    ids = _seed(client_db)
    from stoa.models import Brain as BrainRow
    from stoa.auth.tokens import mint_token
    s = client_db._stoa_session_factory()
    owner = s.query(IdentityRow).filter_by(subject=ids["owner"]).one()
    elsewhere = BrainRow(name="elsewhere", owner_id=owner.id); s.add(elsewhere); s.flush()
    raw, _ = mint_token(s, ids["writer_id"], name="scoped", scope="write",
                        brain_scope=ids["brain_id"]); s.commit()
    other_bid = str(elsewhere.id); s.close()
    hdr = {"Authorization": f"Bearer {raw}"}
    r = client_db.post("/auth/tokens", headers=hdr,
                       json={"name": "cross", "scope": "read", "brain_scope": other_bid})
    assert r.status_code == 403
    _restore_none(monkeypatch)


def test_redteam_cascade_revoked_token_is_dead_at_auth_time(client_db, monkeypatch):
    """(b) end-to-end: after the owner revokes a grant, the cascade-revoked brain-scoped token is not
    just flagged — identity_from_bearer rejects it (revoked_at set) so no live credential survives the
    access removal. (Belt-and-suspenders: authorize_brain also re-checks the now-absent grant.)"""
    _oidc(monkeypatch)
    ids = _seed(client_db)
    from stoa.auth.tokens import mint_token, identity_from_bearer
    s = client_db._stoa_session_factory()
    raw, tok = mint_token(s, ids["writer_id"], name="here", scope="write",
                          brain_scope=ids["brain_id"]); s.commit(); s.close()
    # sanity: the token resolves BEFORE revocation
    s = client_db._stoa_session_factory()
    assert identity_from_bearer(s, raw) is not None; s.close()
    # owner revokes the writer's grant → cascade
    _as(client_db, ids["owner"], "owner@x.io")
    assert client_db.delete(f"/auth/brains/{ids['brain']}/grants/{ids['writer_id']}").status_code == 200
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    # the token is now a dead credential
    s = client_db._stoa_session_factory()
    assert identity_from_bearer(s, raw) is None; s.close()
    _restore_none(monkeypatch)
