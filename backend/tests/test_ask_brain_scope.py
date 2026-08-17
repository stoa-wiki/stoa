"""The /ask READ path (and the GET /brains list) must honor a brain-scoped PAT.

authorize_brain enforces brain_scope confinement only on the WRITE path (via _authorize_file_back
on /ask, and the require_brain dep elsewhere). A plain /ask READ resolves its search set from
visible_brain_ids(owner_id) — the identity's FULL owned+granted set — and never consults the
presenting token's brain_scope. So a PAT scoped to brain A could /ask (READ) brain B the same
identity owns. GET /brains had the sibling leak: a scoped PAT listed ALL the owner's brains.

These tests drive the REAL token path (mint_token + Bearer header) because the confinement reads the
live token via token_brain_scope_for_request — a current_identity dependency-override carries no
token, so brain_scope would be None and the fix wouldn't be exercised.
"""


def _setup_owner_two_brains(client_db, *, subject: str, email: str, scope_to_a: bool):
    """Owner of A+B; mint a read PAT scoped to A (scope_to_a) or unscoped (None). Returns
    (raw_token, a_id, b_id). Uses the real mint_token + Bearer path so the confinement (which reads
    the live token) is actually exercised."""
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.tokens import mint_token
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject=subject, email=email, is_owner=True)
    s.add(me); s.commit()
    a = Brain(name="A", owner_id=me.id); b = Brain(name="B", owner_id=me.id)
    s.add_all([a, b]); s.commit()
    raw, _ = mint_token(s, me.id, name="tok", scope="read",
                        brain_scope=(a.id if scope_to_a else None))
    s.commit()
    a_id, b_id = str(a.id), str(b.id)
    s.close()
    return raw, a_id, b_id


def _spy_run_answer(chat_mod, seen, monkeypatch):
    """Spy the blocking /ask synthesis seam (run_answer) — capture the scoped brain_ids and return a
    minimal ChatAnswer so retrieval never actually runs (deterministic 200)."""
    from stoa.retrieval.schemas import ChatAnswer

    def _spy(*args, **kw):
        seen["brain_ids"] = [str(x) for x in (kw.get("brain_ids") or [])]
        return ChatAnswer(text="ok")

    monkeypatch.setattr(chat_mod, "run_answer", _spy, raising=True)


def _spy_retrieve(chat_mod, seen, monkeypatch):
    """Spy the streaming /ask/stream retrieval seam — capture brain_ids, return an empty Retrieval so
    the fake-provider stream completes cleanly."""
    from stoa.retrieval.schemas import Retrieval, ContextBlock

    def _spy(*args, **kw):
        bids = kw.get("brain_ids")
        if bids is None:
            bids = args[3] if len(args) > 3 else []
        seen["brain_ids"] = [str(x) for x in bids]
        return Retrieval(prompt="", context=ContextBlock(text=""))

    monkeypatch.setattr(chat_mod, "retrieve", _spy, raising=True)


# --------------------------------------------------------------------------- B1: /ask + /ask/stream


def test_ask_with_brain_scoped_pat_cannot_read_other_owned_brain(client_db, monkeypatch):
    # A-scoped PAT asking on brain B (same owner) → 404. The 404 fires in _brain_ids, before
    # retrieval — the primary proof the read set was confined.
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    raw, a_id, b_id = _setup_owner_two_brains(
        client_db, subject="oidc|s1", email="s1@x.io", scope_to_a=True)
    hdr = {"Authorization": f"Bearer {raw}"}
    r = client_db.post(f"/brains/{b_id}/ask", json={"question": "hi"}, headers=hdr)
    assert r.status_code == 404
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_ask_stream_with_brain_scoped_pat_cannot_read_other_owned_brain(client_db, monkeypatch):
    # Same confinement on the streaming endpoint — the 404 fires in _brain_ids before streaming starts.
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    raw, a_id, b_id = _setup_owner_two_brains(
        client_db, subject="oidc|s2", email="s2@x.io", scope_to_a=True)
    hdr = {"Authorization": f"Bearer {raw}"}
    r = client_db.post(f"/brains/{b_id}/ask/stream", json={"question": "hi"}, headers=hdr)
    assert r.status_code == 404
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_ask_with_brain_scoped_pat_can_read_its_own_brain(client_db, monkeypatch):
    # No regression: the A-scoped PAT can still /ask its OWN brain A → 200.
    from stoa.api import deps
    import stoa.api.routes.chat as chat_mod
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    raw, a_id, b_id = _setup_owner_two_brains(
        client_db, subject="oidc|s3", email="s3@x.io", scope_to_a=True)
    seen: dict = {}
    _spy_run_answer(chat_mod, seen, monkeypatch)
    hdr = {"Authorization": f"Bearer {raw}"}
    r = client_db.post(f"/brains/{a_id}/ask", json={"question": "hi"}, headers=hdr)
    assert r.status_code == 200
    assert seen.get("brain_ids") == [a_id]
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_ask_unscoped_pat_reaches_all_owned_brains(client_db, monkeypatch):
    # No regression: an UNSCOPED PAT (brain_scope=None) reaches any owned brain → 200 on both A & B.
    from stoa.api import deps
    import stoa.api.routes.chat as chat_mod
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    raw, a_id, b_id = _setup_owner_two_brains(
        client_db, subject="oidc|s4", email="s4@x.io", scope_to_a=False)
    seen: dict = {}
    _spy_run_answer(chat_mod, seen, monkeypatch)
    hdr = {"Authorization": f"Bearer {raw}"}
    assert client_db.post(f"/brains/{a_id}/ask", json={"question": "hi"}, headers=hdr).status_code == 200
    assert client_db.post(f"/brains/{b_id}/ask", json={"question": "hi"}, headers=hdr).status_code == 200
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_ask_brain_scoped_pat_drops_out_of_scope_also_brain(client_db, monkeypatch):
    # A-scoped PAT, /ask on A with also_brain_ids=[B] → 200 but B is DROPPED from the retrieval set
    # (never leaked). brain_ids reaching synthesis is [A] only.
    from stoa.api import deps
    import stoa.api.routes.chat as chat_mod
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    raw, a_id, b_id = _setup_owner_two_brains(
        client_db, subject="oidc|s5", email="s5@x.io", scope_to_a=True)
    seen: dict = {}
    _spy_run_answer(chat_mod, seen, monkeypatch)
    hdr = {"Authorization": f"Bearer {raw}"}
    r = client_db.post(f"/brains/{a_id}/ask",
                       json={"question": "hi", "also_brain_ids": [b_id]}, headers=hdr)
    assert r.status_code == 200
    assert seen.get("brain_ids") == [a_id], "out-of-scope also_brain B must be dropped, not leaked"
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_ask_stream_brain_scoped_pat_drops_out_of_scope_also_brain(client_db, monkeypatch):
    # Streaming twin of the drop test: retrieve() sees [A] only when an A-scoped PAT passes also=[B].
    from stoa.api import deps
    import stoa.api.routes.chat as chat_mod
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    raw, a_id, b_id = _setup_owner_two_brains(
        client_db, subject="oidc|s6", email="s6@x.io", scope_to_a=True)
    seen: dict = {}
    _spy_retrieve(chat_mod, seen, monkeypatch)
    hdr = {"Authorization": f"Bearer {raw}"}
    r = client_db.post(f"/brains/{a_id}/ask/stream",
                       json={"question": "hi", "also_brain_ids": [b_id]}, headers=hdr)
    assert r.status_code == 200
    assert seen.get("brain_ids") == [a_id], "out-of-scope also_brain B must be dropped on the stream too"
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


# --------------------------------------------------------------------------- B2: GET /brains list


def test_list_brains_with_brain_scoped_pat_lists_only_that_brain(client_db, monkeypatch):
    # The sibling leak: an A-scoped PAT listing /brains must see ONLY brain A, never sibling B.
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    raw, a_id, b_id = _setup_owner_two_brains(
        client_db, subject="oidc|s7", email="s7@x.io", scope_to_a=True)
    hdr = {"Authorization": f"Bearer {raw}"}
    r = client_db.get("/brains", headers=hdr)
    assert r.status_code == 200
    ids = {b["id"] for b in r.json()}
    assert ids == {a_id}, f"scoped PAT must list only its brain; got {ids}"
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_list_brains_unscoped_pat_lists_all(client_db, monkeypatch):
    # No regression: an unscoped PAT lists both owned brains.
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    raw, a_id, b_id = _setup_owner_two_brains(
        client_db, subject="oidc|s8", email="s8@x.io", scope_to_a=False)
    hdr = {"Authorization": f"Bearer {raw}"}
    r = client_db.get("/brains", headers=hdr)
    assert r.status_code == 200
    ids = {b["id"] for b in r.json()}
    assert ids == {a_id, b_id}, f"unscoped PAT must list all owned brains; got {ids}"
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
