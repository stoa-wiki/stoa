"""RED-TEAM (per-stage model-editing owner-share gate) — adversarial attacks on the
put_brain_models gate + the owner-only /models-shared setter.

This gate mirrors the shipped curation gate BYTE-FOR-BYTE: PUT /brains/{id}/models still requires
write (require_brain("write")), and ON TOP of that a NON-OWNER write-grantee may change per-stage models
ONLY when the owner opted the brain into models_shared (the owner-only setter, default FALSE). These
attacks go beyond the implementer's own test_api_brain_models.py, targeting the angles it doesn't cover:

  * (a) a write-grantee CANNOT change models when the flag is OFF (403 + the model in the DB is unchanged);
  * (b) a write-grantee CAN once the owner turned the flag ON (200 + the model actually changed);
  * (c) a write-grantee CANNOT flip the flag via the owner-only setter (require_owner → 403; flag unchanged);
  * (d) the brain's OWNER ALWAYS edits regardless of the flag;
  * (e) none-mode's implicit owner always edits + the flag defaults FALSE (byte-identical single-user);
  * (f) a READ-grantee — even with a WRITE-scoped PAT — is STILL 403 (write is required; the ROLE gate,
    isolated from the token-scope gate);
  * no-stale-allow: flag true→false via the setter must re-forbid a write-grantee (fresh read each request);
  * body-injection: smuggling models_shared/enabled into the PUT /models body must NOT relax the gate;
  * cross-owner: an INSTANCE-owner write-granted ANOTHER owner's brain is 403'd on the setter (owner residual);
  * the double owner-resolution divergence: a write-grantee on a NULL-owner brain in a NON-none mode must
    NOT be mistaken for the owner (gates on the flag).

Every test that passes here is a PASS-DEFENSE (the gate held). All drive the REAL token / real request path
against the testcontainers pg17 client_db, mirroring test_redteam_curation.py.
"""
from __future__ import annotations

import uuid


# ---------------------------------------------------------------- shared helpers
def _mk_identity(client_db, subject, *, is_owner=False):
    from stoa.models import Identity as IdentityRow
    s = client_db._stoa_session_factory()
    who = IdentityRow(subject=subject, email=f"{subject}@x.io", is_owner=is_owner)
    s.add(who); s.commit()
    ident_id = who.id
    s.close()
    return ident_id


def _mk_brain(client_db, *, owner_id, models_shared=False, name="research"):
    from stoa.models import Brain
    s = client_db._stoa_session_factory()
    b = Brain(name=name, owner_id=owner_id, models_shared=models_shared)
    s.add(b); s.commit()
    bid = str(b.id)
    s.close()
    return bid


def _grant(client_db, brain_id, identity_id, role):
    from stoa.repository_auth import add_grant
    s = client_db._stoa_session_factory()
    add_grant(s, uuid.UUID(brain_id), identity_id, role); s.commit()
    s.close()


def _token(client_db, identity_id, *, scope, brain_scope=None):
    from stoa.auth.tokens import mint_token
    s = client_db._stoa_session_factory()
    raw, _ = mint_token(s, identity_id, name="tok", scope=scope, brain_scope=brain_scope); s.commit()
    s.close()
    return raw


def _flag_in_db(client_db, brain_id):
    from stoa.models import Brain
    s = client_db._stoa_session_factory()
    try:
        return s.get(Brain, uuid.UUID(brain_id)).models_shared
    finally:
        s.close()


def _set_flag_in_db(client_db, brain_id, value):
    """Directly flip the DB flag (bypasses the setter — used to seed state for divergence probes)."""
    from stoa.models import Brain
    s = client_db._stoa_session_factory()
    b = s.get(Brain, uuid.UUID(brain_id)); b.models_shared = value; s.commit()
    s.close()


def _chat_override_in_db(client_db, brain_id):
    """The brain's per-stage `chat` override (None when unset) — the unambiguous did-the-write-land probe
    (the PUT writes task_model_overrides directly, independent of the instance-default fallback on read)."""
    from stoa.models import Brain
    s = client_db._stoa_session_factory()
    try:
        return (s.get(Brain, uuid.UUID(brain_id)).task_model_overrides or {}).get("chat")
    finally:
        s.close()


def _put_models(client_db, brain_id, *, hdr=None, overrides=None, extra=None):
    body = {"overrides": overrides if overrides is not None else {"chat": "openai/gpt-5.5"}}
    if extra:
        body.update(extra)
    return client_db.put(f"/brains/{brain_id}/models", json=body, headers=hdr or {})


def _oidc(monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)


def _none(monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


# ==================================================================== ATTACK 1 (a): flag off → forbidden
def test_write_grantee_cannot_edit_models_when_flag_off(client_db, monkeypatch):
    """A write-grantee (NOT the owner) with a WRITE-scoped PAT must be 403'd from PUT /models when the
    owner has NOT shared model control (flag off, the default). The model in the DB must be UNCHANGED —
    the gate precedes any write."""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|ms-own1", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, models_shared=False)
    writer = _mk_identity(client_db, "oidc|ms-writer1")
    _grant(client_db, bid, writer, "write")
    hdr = {"Authorization": f"Bearer {_token(client_db, writer, scope='write')}"}
    r = _put_models(client_db, bid, hdr=hdr)
    _none(monkeypatch)
    assert r.status_code == 403, f"write-grantee edited models with flag off: {r.status_code} {r.text!r}"
    assert _chat_override_in_db(client_db, bid) is None, "models must be UNCHANGED (gate precedes write)"


# ==================================================================== ATTACK 1 (b): flag on → allowed
def test_write_grantee_can_edit_models_when_owner_shared(client_db, monkeypatch):
    """Once the owner turned models_shared ON, the write-grantee CAN change per-stage models (200) and the
    model actually changes in the DB."""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|ms-own2", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, models_shared=True)
    writer = _mk_identity(client_db, "oidc|ms-writer2")
    _grant(client_db, bid, writer, "write")
    hdr = {"Authorization": f"Bearer {_token(client_db, writer, scope='write')}"}
    r = _put_models(client_db, bid, hdr=hdr)
    _none(monkeypatch)
    assert r.status_code == 200, f"write-grantee NOT allowed after owner shared: {r.status_code} {r.text!r}"
    assert _chat_override_in_db(client_db, bid) == "openai/gpt-5.5", "the model change must have landed"


# ==================================================================== ATTACK 2: no-stale-allow lifecycle
def test_write_grantee_no_stale_allow_after_reflip(client_db, monkeypatch):
    """Flag lifecycle with NO stale allow: write-grantee 403 (off) → owner sets true → 200 → owner sets
    false again → 403 again. The gate must read the flag FRESH each request (never cache an allow)."""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|ms-own3", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, models_shared=False)
    writer = _mk_identity(client_db, "oidc|ms-writer3")
    _grant(client_db, bid, writer, "write")
    whdr = {"Authorization": f"Bearer {_token(client_db, writer, scope='write')}"}
    ohdr = {"Authorization": f"Bearer {_token(client_db, owner, scope='write')}"}

    r_off1 = _put_models(client_db, bid, hdr=whdr, overrides={"chat": "openai/gpt-5.5"})
    set_on = client_db.post(f"/brains/{bid}/models-shared", json={"enabled": True}, headers=ohdr)
    r_on = _put_models(client_db, bid, hdr=whdr, overrides={"chat": "openai/gpt-5.5"})
    set_off = client_db.post(f"/brains/{bid}/models-shared", json={"enabled": False}, headers=ohdr)
    r_off2 = _put_models(client_db, bid, hdr=whdr, overrides={"chat": "bedrock/us.anthropic.claude-opus-4-8"})
    _none(monkeypatch)

    assert r_off1.status_code == 403, f"writer edited models with flag off: {r_off1.text!r}"
    assert set_on.status_code == 200 and set_on.json() == {"models_shared": True}
    assert r_on.status_code == 200, f"writer NOT allowed after owner shared: {r_on.text!r}"
    assert set_off.status_code == 200 and set_off.json() == {"models_shared": False}
    assert r_off2.status_code == 403, f"STALE ALLOW: writer still edited after owner un-shared: {r_off2.text!r}"
    # The last (blocked) attempt must not have overwritten the flag-on write.
    assert _chat_override_in_db(client_db, bid) == "openai/gpt-5.5", "the un-shared write must not have landed"


# ==================================================================== ATTACK 3 (c): setter is owner-only
def test_write_grantee_cannot_use_setter(client_db, monkeypatch):
    """A WRITE-grantee (not the instance owner) must NOT be able to flip models_shared via the owner-only
    setter. require_owner → 403 before any mutation; flag unchanged."""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|ms-own4", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, models_shared=False)
    writer = _mk_identity(client_db, "oidc|ms-writer4")
    _grant(client_db, bid, writer, "write")
    whdr = {"Authorization": f"Bearer {_token(client_db, writer, scope='write')}"}
    r = client_db.post(f"/brains/{bid}/models-shared", json={"enabled": True}, headers=whdr)
    _none(monkeypatch)
    assert r.status_code == 403, f"write-grantee flipped the flag: {r.status_code} {r.text!r}"
    assert _flag_in_db(client_db, bid) is False, "flag must be UNCHANGED after a non-owner setter attempt"


def test_put_models_body_flag_injection_is_ignored(client_db, monkeypatch):
    """Injecting models_shared / enabled extras into the PUT /models body must NOT relax the gate: a
    write-grantee with flag=false stays 403, the DB flag stays false (unreachable via this path), and the
    model is unchanged."""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|ms-own5", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, models_shared=False)
    writer = _mk_identity(client_db, "oidc|ms-writer5")
    _grant(client_db, bid, writer, "write")
    whdr = {"Authorization": f"Bearer {_token(client_db, writer, scope='write')}"}
    r = _put_models(client_db, bid, hdr=whdr,
                    extra={"models_shared": True, "enabled": True, "is_owner": True, "owner": True})
    _none(monkeypatch)
    assert r.status_code == 403, f"body-injected flag relaxed the gate: {r.status_code} {r.text!r}"
    assert _flag_in_db(client_db, bid) is False, "PUT /models body must NOT be able to set models_shared"
    assert _chat_override_in_db(client_db, bid) is None, "models must be UNCHANGED (gate held)"


# ==================================================================== ATTACK 4 (d): owner always edits
def test_owner_always_edits_regardless_of_flag(client_db, monkeypatch):
    """The brain's TRUE owner (write PAT) always changes models, even with the flag OFF (is_brain_owner
    True → the gate never consults the flag for the owner)."""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|ms-own6", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, models_shared=False)
    hdr = {"Authorization": f"Bearer {_token(client_db, owner, scope='write')}"}
    r = _put_models(client_db, bid, hdr=hdr)
    _none(monkeypatch)
    assert r.status_code == 200, f"real owner wrongly denied with flag off: {r.status_code} {r.text!r}"
    assert _chat_override_in_db(client_db, bid) == "openai/gpt-5.5"


# ==================================================================== ATTACK 5 (e): none-mode byte-identical
def test_none_mode_implicit_owner_always_edits_and_flag_defaults_false(client_db):
    """none-mode (default): the implicit owner owns the NULL-owner brains, so the flag defaults FALSE and
    the owner always edits — byte-identical single-user (the gate never touches a self-hoster)."""
    created = client_db.post("/brains", json={"name": "B"}).json()
    assert created["models_shared"] is False
    bid = created["id"]
    r = _put_models(client_db, bid)
    assert r.status_code == 200
    assert _chat_override_in_db(client_db, bid) == "openai/gpt-5.5"


# ==================================================================== ATTACK 6 (f): read-grantee role gate
def test_read_grantee_writescope_token_still_403(client_db, monkeypatch):
    """A READ-grantee who presents a WRITE-scoped PAT must STILL 403 on PUT /models — the ROLE gate
    (grant=read, require_brain("write")) holds independently of the token scope AND of models_shared. The
    flag is ON here (irrelevant for a read grant); write scope means the token-scope 403 CANNOT fire, so a
    403 proves the write-role requirement holds (write is required, not merely the flag)."""
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|ms-own7", is_owner=True)
    bid = _mk_brain(client_db, owner_id=owner, models_shared=True)  # flag ON — irrelevant for a read grant
    reader = _mk_identity(client_db, "oidc|ms-reader7")
    _grant(client_db, bid, reader, "read")
    hdr = {"Authorization": f"Bearer {_token(client_db, reader, scope='write')}"}
    r = _put_models(client_db, bid, hdr=hdr)
    _none(monkeypatch)
    assert r.status_code == 403, f"read-grantee+write-token edited models: {r.status_code} {r.text!r}"
    assert _chat_override_in_db(client_db, bid) is None, "models must be UNCHANGED (write role required)"


# ==================================================================== ATTACK 7: cross-owner on the setter
def test_write_grantee_instance_owner_cannot_flip_flag_on_anothers_brain(client_db, monkeypatch):
    """The owner-residual escalation on the models-shared setter: B is the INSTANCE owner (require_owner
    passes) AND holds a WRITE grant on A's brain X (authorize_brain('write') passes). B must STILL be 403'd
    from flipping X's models_shared — B does not OWN X. The flag must be UNCHANGED."""
    _oidc(monkeypatch)
    a = _mk_identity(client_db, "oidc|ms-ownerA", is_owner=False)
    bid = _mk_brain(client_db, owner_id=a, models_shared=False)
    b = _mk_identity(client_db, "oidc|ms-instowner", is_owner=True)  # instance owner + write-grantee
    _grant(client_db, bid, b, "write")
    hdr = {"Authorization": f"Bearer {_token(client_db, b, scope='write')}"}
    r = client_db.post(f"/brains/{bid}/models-shared", json={"enabled": True}, headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 403, f"write-grantee instance-owner flipped ANOTHER owner's flag: {r.text!r}"
    assert _flag_in_db(client_db, bid) is False, "X.models_shared must be UNCHANGED (cross-owner grantee denied)"


# ==================================================================== ATTACK 8: divergence probe
def test_null_owner_brain_write_grantee_nonnone_mode_gates_on_flag(client_db, monkeypatch):
    """The double owner-resolution divergence probe: in a NON-none mode, a write-grantee on a NULL-owner
    brain must NOT be mistaken for the owner (brain.owner_id is None, caller owner_id is a real uuid →
    is_brain_owner must be False). So with the flag OFF → 403; once the flag is ON → 200. If the gate ever
    ALLOWED with the flag off, is_brain_owner had wrongly diverged to True."""
    _oidc(monkeypatch)
    bid = _mk_brain(client_db, owner_id=None, models_shared=False, name="null-owner")  # legacy NULL-owner brain
    writer = _mk_identity(client_db, "oidc|ms-writer8")
    _grant(client_db, bid, writer, "write")
    hdr = {"Authorization": f"Bearer {_token(client_db, writer, scope='write')}"}
    r_off = _put_models(client_db, bid, hdr=hdr)
    _set_flag_in_db(client_db, bid, True)
    r_on = _put_models(client_db, bid, hdr=hdr)
    _none(monkeypatch)
    assert r_off.status_code == 403, (
        f"DIVERGENCE: write-grantee treated as OWNER on a NULL-owner brain (flag off): "
        f"{r_off.status_code} {r_off.text!r}")
    assert r_on.status_code == 200, f"write-grantee not allowed after flag on: {r_on.text!r}"
