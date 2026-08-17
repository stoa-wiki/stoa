def test_ask_drops_unvisible_also_brain_ids(client_db, monkeypatch):
    # THE exfiltration boundary: caller owns A, has NO access to B. Asking on A with
    # also_brain_ids=[B] must DROP B (not error, not leak) — retrieval runs over [A] only, so a
    # citation can never cross a brain boundary the caller can't see (chat._brain_ids line 47).
    from stoa.api import deps
    from stoa.auth.deps import current_identity
    from stoa.auth.identity import Identity
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.retrieval.schemas import Retrieval, ContextBlock
    import stoa.api.routes.chat as chat_mod
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); s.add(me); s.commit()
    other = IdentityRow(subject="oidc|other", email="o@x.io"); s.add(other); s.commit()
    a = Brain(name="A", owner_id=me.id); b = Brain(name="B", owner_id=other.id)
    s.add_all([a, b]); s.commit()
    a_id, b_id = str(a.id), str(b.id); s.close()
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|me", email="me@x.io", source="oidc")

    # Spy on the SAME `retrieve` the ask/stream route actually calls (imported into chat's module
    # namespace at import time — patch it there, the true seam). Capture the scoped brain_ids that
    # reach retrieval and return an empty Retrieval so the fake-LLM stream completes cleanly (no
    # raise-to-short-circuit needed; client_db defaults to the fake provider).
    seen: dict = {}

    def _spy(*args, **kw):
        bids = kw.get("brain_ids")
        if bids is None:  # positional fallback: retrieve(session, settings, llm, brain_ids, ...)
            bids = args[3] if len(args) > 3 else []
        seen["brain_ids"] = [str(x) for x in bids]
        return Retrieval(prompt="", context=ContextBlock(text=""))

    monkeypatch.setattr(chat_mod, "retrieve", _spy, raising=True)
    r = client_db.post(f"/brains/{a_id}/ask/stream", json={"question": "hi", "also_brain_ids": [b_id]})
    # The scope decision happens BEFORE any streaming, in _brain_ids → retrieve. The essential proof:
    assert seen.get("brain_ids") is not None, "retrieve was never reached (scoping ran)"
    assert a_id in seen["brain_ids"], "primary visible brain A must be retrieved"
    assert b_id not in seen["brain_ids"], "unvisible also_brain_id B must be DROPPED (exfil boundary)"
    # And the request itself succeeds (drop, not error) — B is silently excluded, not a 4xx/5xx.
    assert r.status_code == 200
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_ask_on_unowned_brain_is_404_when_auth_on(client_db, monkeypatch):
    from stoa.api import deps
    from stoa.auth.deps import current_identity
    from stoa.auth.identity import Identity
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    # create a brain owned by someone else directly in the DB
    import uuid
    from stoa.models import Identity as IdentityRow, Brain
    s = client_db._stoa_session_factory()
    other = IdentityRow(subject="oidc|other", email="o@x.io"); s.add(other); s.commit()
    brain = Brain(name="theirs", owner_id=other.id); s.add(brain); s.commit()
    bid = str(brain.id); s.close()
    # caller is a DIFFERENT identity with no grant
    app = client_db._stoa_app
    app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|me", email="me@x.io", source="oidc")
    r = client_db.post(f"/brains/{bid}/ask", json={"question": "hi", "also_brain_ids": []})
    assert r.status_code == 404
    app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
