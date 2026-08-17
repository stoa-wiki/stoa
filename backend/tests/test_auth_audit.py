"""Auth audit-logging.

Proves the AuthAuditLog capture layer: record_auth_event appends an append-only row, list_auth_events
returns newest-first, event/detail are truncated to the column widths, and — the resiliency
invariant — a failing audit write NEVER propagates (the auth action it records must survive)."""
from __future__ import annotations


def test_record_and_list_events(db_session):
    from stoa.models import Identity as IdentityRow
    from stoa.auth.audit import record_auth_event, list_auth_events
    me = IdentityRow(subject="oidc|a", email="a@x.io"); db_session.add(me); db_session.flush()
    record_auth_event(db_session, actor_id=me.id, event="oauth_consent_granted", detail="client=cid scope=read"); db_session.flush()
    events = list_auth_events(db_session, actor_id=me.id)
    assert len(events) == 1 and events[0].event == "oauth_consent_granted"
    assert "cid" in events[0].detail and events[0].created_at is not None


def test_events_ordered_newest_first(db_session):
    from stoa.models import Identity as IdentityRow
    from stoa.auth.audit import record_auth_event, list_auth_events
    me = IdentityRow(subject="oidc|b", email="b@x.io"); db_session.add(me); db_session.flush()
    record_auth_event(db_session, actor_id=me.id, event="auth.login", detail="provider=google"); db_session.flush()
    record_auth_event(db_session, actor_id=me.id, event="token.minted", detail="scope=read last4=abcd"); db_session.flush()
    events = list_auth_events(db_session, actor_id=me.id)
    assert [e.event for e in events] == ["token.minted", "auth.login"]  # newest first


def test_event_truncation(db_session):
    from stoa.models import Identity as IdentityRow
    from stoa.auth.audit import record_auth_event, list_auth_events
    me = IdentityRow(subject="oidc|c", email="c@x.io"); db_session.add(me); db_session.flush()
    record_auth_event(db_session, actor_id=me.id, event="x" * 100, detail="y" * 5000); db_session.flush()
    e = list_auth_events(db_session, actor_id=me.id)[0]
    assert len(e.event) <= 60 and len(e.detail) <= 1000


def test_audit_failure_is_non_fatal(db_session, monkeypatch):
    # A failing audit write must NOT raise — the auth action it records must survive.
    from stoa.auth import audit
    import stoa.auth.audit as audit_mod

    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(audit_mod, "AuthAuditLog", boom)
    # Should not raise:
    audit.record_auth_event(db_session, actor_id=None, event="auth.login", detail="x")
    # And the session must remain usable (the try/except guard swallowed the construction error).
    from stoa.models import Identity as IdentityRow
    me = IdentityRow(subject="oidc|survivor", email="s@x.io"); db_session.add(me); db_session.flush()
    assert db_session.get(IdentityRow, me.id) is not None


def test_audit_flush_failure_is_non_fatal_and_session_recovers(db_session):
    """The teeth of the resiliency contract: force the failure at FLUSH time (real SQL), not at
    construction — so the SAVEPOINT (begin_nested) is what has to save us. Without begin_nested, the
    FK-violation flush would poison the outer transaction and the subsequent insert would error.

    actor_id points at a non-existent identity → the AuthAuditLog insert violates the
    auth_audit_log.actor_id → identities FK, raising IntegrityError on flush INSIDE the savepoint."""
    import uuid
    from stoa.models import Identity as IdentityRow
    from stoa.auth.audit import record_auth_event, list_auth_events
    record_auth_event(db_session, actor_id=uuid.uuid4(), event="auth.login", detail="provider=google")
    # Must not have raised; the outer session must still be usable:
    me = IdentityRow(subject="oidc|recover", email="r@x.io"); db_session.add(me); db_session.flush()
    assert db_session.get(IdentityRow, me.id) is not None
    # And a VALID audit write for a real actor still works (proves the txn wasn't poisoned):
    record_auth_event(db_session, actor_id=me.id, event="auth.login", detail="ok"); db_session.flush()
    assert any(e.event == "auth.login" and e.detail == "ok"
               for e in list_auth_events(db_session, actor_id=me.id))


def test_real_mutation_commits_with_audit_row(oauth_as_client):
    """Integration: an OAuth consent approve writes BOTH the authorization code AND an audit row in
    the same committed transaction — proving audit capture doesn't block (or get rolled back with) the
    real auth mutation. Drives the consent-approve flow end-to-end over the wire."""
    import hashlib, base64, os
    from stoa.models import Identity as IdentityRow, OAuthAuthorizationCode, AuthAuditLog
    from stoa.oauth import store

    client, factory = oauth_as_client

    # Seed a logged-in owner + a registered public client, and open a pending-auth in the stash.
    with factory() as s:
        owner = IdentityRow(subject="oidc|owner", email="owner@x.io", is_owner=True)
        s.add(owner); s.flush()
        store.save_client(
            s, client_id="cid-audit", client_secret=None, redirect_uris=["https://app.example.com/cb"],
            token_endpoint_auth_method="none", grant_types=["authorization_code"],
            response_types=["code"], scope="read", client_name="Auditee", owner_id=None)
        owner_id = owner.id
        s.commit()

    # Authenticate the browser session as the owner via the app's session store.
    app = client.app
    sid = app.state.session_store.create(subject="oidc|owner", email="owner@x.io", display_name="")
    client.cookies.set("__Host-stoa_session", sid)

    # Stash a pending-auth (the broker step normally done by provider.authorize).
    from stoa.oauth.consent import PendingAuth
    verifier = base64.urlsafe_b64encode(os.urandom(32)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    pa = PendingAuth(client_id="cid-audit", redirect_uri="https://app.example.com/cb", scope="read",
                     resource=None, code_challenge=challenge, state="st", client_name="Auditee")
    rid = app.state.oauth_provider.stash.put(pa)

    # CSRF token for the cookie session, then approve. Origin must be an allowed same-origin value
    # (http://testserver is TestClient's default base) or csrf_protect 403s on the cookie-authed write.
    csrf = client.get("/api/auth/csrf").json()["csrf"]
    resp = client.post(f"/api/oauth/consent/{rid}", json={"approve": True},
                       headers={"Origin": "http://testserver", "X-CSRF-Token": csrf})
    assert resp.status_code == 200, resp.text
    assert "code=" in resp.json()["redirect_to"]

    # BOTH rows committed: the auth code AND the audit row for this owner.
    with factory() as s:
        codes = s.query(OAuthAuthorizationCode).filter_by(client_id="cid-audit").all()
        assert len(codes) == 1
        audits = s.query(AuthAuditLog).filter_by(actor_id=owner_id).all()
        assert len(audits) >= 1
        assert any(a.event.startswith("oauth") for a in audits)
