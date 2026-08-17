"""Conversation CRUD REST endpoints for the threads-history sidebar.

Four additive, owner/scope-guarded, thread-PRIVATE endpoints:
  * GET  /brains/{brain_id}/conversations         — the CALLER's threads for a brain, newest-first
  * POST /brains/{brain_id}/conversations         — create an empty thread owned by the caller
  * GET  /conversations/{conversation_id}/messages — the transcript, oldest-first
  * DELETE /conversations/{conversation_id}         — delete the caller's thread (messages cascade)

Fail-closed everywhere: a caller only sees/gets/deletes THEIR OWN conversations (owner_id match) and
only for brains they can read. Cross-owner / cross-brain / malformed / non-existent → 404 (never leak,
never 500). none-mode: owner_id None → the NULL-owner threads (single-user byte-identical).

These mirror tests/test_api_brains.py's fixtures (client_db, identities, grants, bearer tokens) and run
against testcontainers pg17."""
import uuid as _uuid
from datetime import datetime, timedelta, timezone


# --------------------------------------------------------------------------------------------------
# none-mode (no auth): full CRUD works for the implicit owner (NULL-owner threads).
# --------------------------------------------------------------------------------------------------
def test_create_conversation_then_appears_in_list(client_db):
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]

    r = client_db.post(f"/brains/{bid}/conversations", json={"title": "First thread"})
    assert r.status_code == 201
    body = r.json()
    cid = body["id"]
    assert body["title"] == "First thread"
    assert "updated_at" in body

    lst = client_db.get(f"/brains/{bid}/conversations")
    assert lst.status_code == 200
    assert any(c["id"] == cid and c["title"] == "First thread" for c in lst.json())


def test_create_conversation_defaults_empty_title_and_no_body(client_db):
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    # optional body: a POST with no JSON at all still creates an empty thread.
    r = client_db.post(f"/brains/{bid}/conversations")
    assert r.status_code == 201
    assert r.json()["title"] == ""


def test_list_newest_first_and_scoped_to_the_brain(client_db):
    """Conversations sort newest-first (updated_at desc) and are scoped to the path brain — a thread
    on a DIFFERENT brain never leaks into this brain's list."""
    b1 = client_db.post("/brains", json={"name": "B1"}).json()["id"]
    b2 = client_db.post("/brains", json={"name": "B2"}).json()["id"]

    c_old = client_db.post(f"/brains/{b1}/conversations", json={"title": "old"}).json()["id"]
    c_mid = client_db.post(f"/brains/{b1}/conversations", json={"title": "mid"}).json()["id"]
    c_new = client_db.post(f"/brains/{b1}/conversations", json={"title": "new"}).json()["id"]
    other = client_db.post(f"/brains/{b2}/conversations", json={"title": "other brain"}).json()["id"]

    # Pin updated_at deterministically (separate requests differ, but make the order explicit).
    from stoa.models import Conversation
    s = client_db._stoa_session_factory()
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for cid, mins in ((c_old, 0), (c_mid, 10), (c_new, 20)):
        s.get(Conversation, _uuid.UUID(cid)).updated_at = base + timedelta(minutes=mins)
    s.commit(); s.close()

    lst = client_db.get(f"/brains/{b1}/conversations").json()
    ids = [c["id"] for c in lst]
    assert ids == [c_new, c_mid, c_old]           # newest-first
    assert other not in ids                        # scoped to b1 only


def test_get_messages_oldest_first(client_db):
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    cid = client_db.post(f"/brains/{bid}/conversations", json={"title": "t"}).json()["id"]

    from stoa.models import Message
    s = client_db._stoa_session_factory()
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    s.add_all([
        Message(conversation_id=_uuid.UUID(cid), brain_id=_uuid.UUID(bid), role="assistant",
                text="second", created_at=base + timedelta(seconds=2)),
        Message(conversation_id=_uuid.UUID(cid), brain_id=_uuid.UUID(bid), role="user",
                text="first", created_at=base + timedelta(seconds=1)),
    ])
    s.commit(); s.close()

    r = client_db.get(f"/conversations/{cid}/messages")
    assert r.status_code == 200
    body = r.json()
    assert body["conversation"]["id"] == cid
    assert [(m["role"], m["text"]) for m in body["messages"]] == [
        ("user", "first"), ("assistant", "second")]        # oldest-first


def test_get_messages_returns_assistant_sources_null_on_user(client_db):
    """Reopened-provenance: MessageOut returns the assistant turn's stored `sources` (JSONB list
    coerced into the SourceOutProvenance shape) and null on the user turn — the contract the frontend
    reopened-thread renderer consumes. Seeds the rows directly to isolate the RETURN mapping."""
    from stoa.models import Message
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    cid = client_db.post(f"/brains/{bid}/conversations", json={"title": "t"}).json()["id"]

    provenance = [{"n": [1], "source_id": "src-1", "source_title": "notes.txt",
                   "brain_name": "B", "brain_id": bid,
                   "stoa_url": f"https://stoa.example.com/brains/{bid}/sources/src-1#passage-0"}]
    s = client_db._stoa_session_factory()
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    s.add_all([
        Message(conversation_id=_uuid.UUID(cid), brain_id=_uuid.UUID(bid), role="user",
                text="Alice joined Acme?", created_at=base + timedelta(seconds=1)),
        Message(conversation_id=_uuid.UUID(cid), brain_id=_uuid.UUID(bid), role="assistant",
                text="Alice joined Acme [1].", sources=provenance,
                created_at=base + timedelta(seconds=2)),
    ])
    s.commit(); s.close()

    body = client_db.get(f"/conversations/{cid}/messages").json()
    msgs = body["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]     # oldest-first
    assert msgs[0].get("sources") is None                          # user turn → null
    asst = msgs[1]["sources"]
    assert asst and asst[0]["source_id"] == "src-1" and asst[0]["n"] == [1]
    assert asst[0]["stoa_url"].endswith("/sources/src-1#passage-0")
    assert asst[0]["brain_id"] == bid


def test_get_messages_404_malformed_and_nonexistent(client_db):
    assert client_db.get("/conversations/not-a-uuid/messages").status_code == 404
    missing = str(_uuid.uuid4())
    assert client_db.get(f"/conversations/{missing}/messages").status_code == 404


def test_delete_conversation_cascades_and_subsequent_get_404s(client_db):
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    cid = client_db.post(f"/brains/{bid}/conversations", json={"title": "t"}).json()["id"]

    from stoa.models import Message
    s = client_db._stoa_session_factory()
    s.add_all([
        Message(conversation_id=_uuid.UUID(cid), brain_id=_uuid.UUID(bid), role="user", text="q"),
        Message(conversation_id=_uuid.UUID(cid), brain_id=_uuid.UUID(bid), role="assistant", text="a"),
    ])
    s.commit(); s.close()

    d = client_db.delete(f"/conversations/{cid}")
    assert d.status_code == 204

    # gone from the list, its messages cascaded, and a subsequent transcript GET 404s.
    assert all(c["id"] != cid for c in client_db.get(f"/brains/{bid}/conversations").json())
    assert client_db.get(f"/conversations/{cid}/messages").status_code == 404

    s = client_db._stoa_session_factory()
    assert s.query(Message).filter_by(conversation_id=_uuid.UUID(cid)).count() == 0
    s.close()


def test_delete_404_malformed_and_nonexistent(client_db):
    assert client_db.delete("/conversations/not-a-uuid").status_code == 404
    assert client_db.delete(f"/conversations/{_uuid.uuid4()}").status_code == 404


def test_create_and_list_404_for_unknown_brain(client_db):
    missing = str(_uuid.uuid4())
    assert client_db.get(f"/brains/{missing}/conversations").status_code == 404
    assert client_db.post(f"/brains/{missing}/conversations", json={"title": "x"}).status_code == 404
    assert client_db.get("/brains/not-a-uuid/conversations").status_code == 404


# --------------------------------------------------------------------------------------------------
# auth-on (bearer PAT): thread privacy + brain-access scoping across identities.
# --------------------------------------------------------------------------------------------------
def _auth_on(client_db, monkeypatch):
    """Flip the shared settings object to oidc so per-request auth resolves the bearer identity.
    Returns a restore-to-none callable (call it once the request(s) have executed, like brains tests)."""
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    return lambda: monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def _hdr(raw):
    return {"Authorization": f"Bearer {raw}"}


def test_thread_privacy_second_identity_not_listed(client_db, monkeypatch):
    """Two identities SHARE one brain (owner + read-grantee). Each creates a thread; each sees ONLY
    its own — a co-grantee's thread on the same brain is private (never listed)."""
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.tokens import mint_token
    from stoa.repository_auth import add_grant

    restore = _auth_on(client_db, monkeypatch)
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject="oidc|owner", email="o@x.io", display_name="Owner", is_owner=True)
    other = IdentityRow(subject="oidc|other", email="ot@x.io", display_name="Other")
    s.add_all([owner, other]); s.commit()
    brain = Brain(name="Shared", owner_id=owner.id); s.add(brain); s.commit()
    add_grant(s, brain.id, other.id, "read"); s.commit()
    owner_raw, _ = mint_token(s, owner.id, name="o", scope="read", brain_scope=None)
    other_raw, _ = mint_token(s, other.id, name="ot", scope="read", brain_scope=None); s.commit()
    bid = str(brain.id); s.close()

    # each creates a thread on the SAME shared brain
    o_cid = client_db.post(f"/brains/{bid}/conversations", json={"title": "owner thread"},
                           headers=_hdr(owner_raw)).json()["id"]
    ot_cid = client_db.post(f"/brains/{bid}/conversations", json={"title": "other thread"},
                            headers=_hdr(other_raw)).json()["id"]

    owner_list = {c["id"] for c in client_db.get(f"/brains/{bid}/conversations",
                                                 headers=_hdr(owner_raw)).json()}
    other_list = {c["id"] for c in client_db.get(f"/brains/{bid}/conversations",
                                                 headers=_hdr(other_raw)).json()}
    restore()
    assert owner_list == {o_cid}          # owner sees ONLY its own thread
    assert other_list == {ot_cid}         # grantee sees ONLY its own thread


def test_get_messages_and_delete_404_for_another_owner(client_db, monkeypatch):
    """A read-grantee on a shared brain still cannot GET or DELETE the OWNER's private thread (404)."""
    from stoa.models import Identity as IdentityRow, Brain, Message
    from stoa.auth.tokens import mint_token
    from stoa.repository_auth import add_grant

    restore = _auth_on(client_db, monkeypatch)
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject="oidc|o2", email="o2@x.io", display_name="O2", is_owner=True)
    other = IdentityRow(subject="oidc|ot2", email="ot2@x.io", display_name="OT2")
    s.add_all([owner, other]); s.commit()
    brain = Brain(name="Shared2", owner_id=owner.id); s.add(brain); s.commit()
    add_grant(s, brain.id, other.id, "read"); s.commit()
    owner_raw, _ = mint_token(s, owner.id, name="o", scope="read", brain_scope=None)
    other_raw, _ = mint_token(s, other.id, name="ot", scope="read", brain_scope=None); s.commit()
    bid = str(brain.id); s.close()

    o_cid = client_db.post(f"/brains/{bid}/conversations", json={"title": "owner"},
                           headers=_hdr(owner_raw)).json()["id"]
    # give the owner's thread a message so a transcript exists to (fail to) fetch.
    s = client_db._stoa_session_factory()
    s.add(Message(conversation_id=_uuid.UUID(o_cid), brain_id=_uuid.UUID(bid),
                  role="user", text="secret", owner_id=None)); s.commit(); s.close()

    # the grantee (can read the brain) still gets 404 on the owner's private thread — both verbs.
    get404 = client_db.get(f"/conversations/{o_cid}/messages", headers=_hdr(other_raw)).status_code
    del404 = client_db.delete(f"/conversations/{o_cid}", headers=_hdr(other_raw)).status_code
    # the owner can read + the thread survives the grantee's failed delete.
    owner_ok = client_db.get(f"/conversations/{o_cid}/messages", headers=_hdr(owner_raw)).status_code
    restore()
    assert get404 == 404
    assert del404 == 404
    assert owner_ok == 200


def test_read_grantee_full_crud_on_own_conversations(client_db, monkeypatch):
    """A read-grantee can CREATE/LIST/GET/DELETE THEIR OWN threads on a shared brain (read access to
    the brain is sufficient — a thread is the caller's own private object)."""
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.tokens import mint_token
    from stoa.repository_auth import add_grant

    restore = _auth_on(client_db, monkeypatch)
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject="oidc|o3", email="o3@x.io", display_name="O3", is_owner=True)
    other = IdentityRow(subject="oidc|ot3", email="ot3@x.io", display_name="OT3")
    s.add_all([owner, other]); s.commit()
    brain = Brain(name="Shared3", owner_id=owner.id); s.add(brain); s.commit()
    add_grant(s, brain.id, other.id, "read"); s.commit()
    other_raw, _ = mint_token(s, other.id, name="ot", scope="read", brain_scope=None); s.commit()
    bid = str(brain.id); s.close()

    create = client_db.post(f"/brains/{bid}/conversations", json={"title": "mine"},
                            headers=_hdr(other_raw))
    cid = create.json()["id"]
    lst = client_db.get(f"/brains/{bid}/conversations", headers=_hdr(other_raw)).json()
    get = client_db.get(f"/conversations/{cid}/messages", headers=_hdr(other_raw))
    dele = client_db.delete(f"/conversations/{cid}", headers=_hdr(other_raw))
    gone = client_db.get(f"/conversations/{cid}/messages", headers=_hdr(other_raw))
    restore()
    assert create.status_code == 201
    assert [c["id"] for c in lst] == [cid]
    assert get.status_code == 200 and get.json()["messages"] == []
    assert dele.status_code == 204
    assert gone.status_code == 404


def test_no_access_identity_404_on_create_and_list(client_db, monkeypatch):
    """An authenticated identity with NO grant + no ownership on a brain gets 404 on both create and
    list — never leaking that the brain exists."""
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.tokens import mint_token

    restore = _auth_on(client_db, monkeypatch)
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject="oidc|o4", email="o4@x.io", display_name="O4", is_owner=True)
    stranger = IdentityRow(subject="oidc|str", email="str@x.io", display_name="Stranger")
    s.add_all([owner, stranger]); s.commit()
    brain = Brain(name="Private", owner_id=owner.id); s.add(brain); s.commit()
    stranger_raw, _ = mint_token(s, stranger.id, name="st", scope="read", brain_scope=None); s.commit()
    bid = str(brain.id); s.close()

    lst = client_db.get(f"/brains/{bid}/conversations", headers=_hdr(stranger_raw))
    cre = client_db.post(f"/brains/{bid}/conversations", json={"title": "x"},
                         headers=_hdr(stranger_raw))
    restore()
    assert lst.status_code == 404
    assert cre.status_code == 404


def test_brain_scoped_token_cannot_reach_conversation_on_another_brain(client_db, monkeypatch):
    """A PAT scoped to brain X cannot GET/DELETE the caller's OWN conversation on brain Y — the token
    brain-scope confinement funnels through authorize_brain → 404 (not even the caller's own thread on
    an out-of-scope brain leaks)."""
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.tokens import mint_token

    restore = _auth_on(client_db, monkeypatch)
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject="oidc|o5", email="o5@x.io", display_name="O5", is_owner=True)
    s.add(owner); s.commit()
    bx = Brain(name="X", owner_id=owner.id)
    by = Brain(name="Y", owner_id=owner.id)
    s.add_all([bx, by]); s.commit()
    # an UNSCOPED token to create the thread on Y, plus a token SCOPED to X only.
    all_raw, _ = mint_token(s, owner.id, name="all", scope="read", brain_scope=None)
    x_raw, _ = mint_token(s, owner.id, name="x-only", scope="read", brain_scope=bx.id); s.commit()
    by_id = str(by.id); s.close()

    cid = client_db.post(f"/brains/{by_id}/conversations", json={"title": "on Y"},
                         headers=_hdr(all_raw)).json()["id"]
    # the X-scoped token owns the identity, owns the thread — but the token can't reach brain Y.
    get_x = client_db.get(f"/conversations/{cid}/messages", headers=_hdr(x_raw)).status_code
    del_x = client_db.delete(f"/conversations/{cid}", headers=_hdr(x_raw)).status_code
    restore()
    assert get_x == 404
    assert del_x == 404
