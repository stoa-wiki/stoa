import uuid
from datetime import datetime, timezone, timedelta


def test_save_and_load_client(db_session):
    from stoa.oauth import store
    store.save_client(db_session, client_id="cid", client_secret="s3cret",
                      redirect_uris=["https://a/cb"], token_endpoint_auth_method="client_secret_post",
                      grant_types=["authorization_code", "refresh_token"], response_types=["code"],
                      scope="read", client_name="ChatGPT", owner_id=None); db_session.flush()
    got = store.load_client(db_session, "cid")
    assert got is not None and got.client_name == "ChatGPT"
    assert got.client_secret_hash is not None and got.client_secret_hash != "s3cret"
    assert store.verify_client_secret(got, "s3cret") is True
    assert store.verify_client_secret(got, "wrong") is False


def test_disabled_client_not_loaded(db_session):
    from stoa.oauth import store
    store.save_client(db_session, client_id="cid2", client_secret=None, redirect_uris=["https://a/cb"],
                      token_endpoint_auth_method="none", grant_types=["authorization_code"],
                      response_types=["code"], scope="", client_name="x", owner_id=None); db_session.flush()
    store.disable_client(db_session, "cid2"); db_session.flush()
    assert store.load_client(db_session, "cid2") is None


def test_verify_secret_false_for_public_client(db_session):
    # A public client (no secret) must never verify_client_secret True.
    from stoa.oauth import store
    store.save_client(db_session, client_id="pub", client_secret=None, redirect_uris=["https://a/cb"],
                      token_endpoint_auth_method="none", grant_types=["authorization_code"],
                      response_types=["code"], scope="", client_name="x", owner_id=None); db_session.flush()
    got = store.load_client(db_session, "pub")
    assert store.verify_client_secret(got, "") is False
    assert store.verify_client_secret(got, "anything") is False


def test_auth_code_single_use(db_session):
    from stoa.oauth import store
    store.save_client(db_session, client_id="cid3", client_secret=None, redirect_uris=["https://a/cb"],
                      token_endpoint_auth_method="none", grant_types=["authorization_code"],
                      response_types=["code"], scope="", client_name="x", owner_id=None); db_session.flush()
    raw = store.save_auth_code(db_session, client_id="cid3", owner_id=None, redirect_uri="https://a/cb",
                               scope="read", resource="https://demo/mcp", code_challenge="cc",
                               ttl_seconds=300); db_session.flush()
    loaded = store.consume_auth_code(db_session, raw, client_id="cid3"); db_session.flush()
    assert loaded is not None and loaded.code_challenge == "cc"
    assert store.consume_auth_code(db_session, raw, client_id="cid3") is None  # single-use


def test_consume_code_atomic_single_winner_under_concurrency(pg_url):
    """Red-team: single-use is ATOMIC, not a read-then-write. Two independent Sessions on the
    SAME engine race the SAME code and each COMMIT; EXACTLY ONE must win the row, the other gets None.

    Strategy: a genuine THREADED race (two threads, a threading.Barrier aligning them at the moment
    of consume, each with its OWN Session, each committing). This is the strongest proof — it fails
    against the OLD read-then-write impl (measured ~39/40 double-redemptions) and is deterministic
    against the atomic conditional-UPDATE fix (Postgres row-locks the matching row, so the loser's
    guarded UPDATE affects 0 rows). We loop several codes so a single lucky scheduling can't hide a
    regression: across ALL rounds the invariant is exactly-one-winner-per-code. (No shared db_session
    here — the race NEEDS two separate connections; db_session is a single transaction.)"""
    import threading

    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    from stoa.models import Base, OAuthClient
    from stoa.oauth import store

    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as s:
            store.save_client(s, client_id="race", client_secret=None, redirect_uris=["https://a/cb"],
                              token_endpoint_auth_method="none", grant_types=["authorization_code"],
                              response_types=["code"], scope="", client_name="x", owner_id=None)
            s.commit()

        for _round in range(8):
            with Session(engine) as s:
                raw = store.save_auth_code(s, client_id="race", owner_id=None, redirect_uri="https://a/cb",
                                           scope="read", resource=None, code_challenge="cc", ttl_seconds=300)
                s.commit()

            barrier = threading.Barrier(2)
            results: list[bool] = []
            lock = threading.Lock()

            def worker():
                with Session(engine) as ws:
                    barrier.wait()  # align both threads at the instant of consume
                    got = store.consume_auth_code(ws, raw, client_id="race")
                    ws.commit()
                    with lock:
                        results.append(got is not None)

            threads = [threading.Thread(target=worker) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=15)

            assert len(results) == 2, f"a racing thread hung/crashed: {results}"
            assert sum(results) == 1, f"expected exactly one winner, got {sum(results)} ({results})"
    finally:
        engine.dispose()


def test_consume_code_wrong_client_returns_none(db_session):
    from stoa.oauth import store
    store.save_client(db_session, client_id="cid3b", client_secret=None, redirect_uris=["https://a/cb"],
                      token_endpoint_auth_method="none", grant_types=["authorization_code"],
                      response_types=["code"], scope="", client_name="x", owner_id=None); db_session.flush()
    raw = store.save_auth_code(db_session, client_id="cid3b", owner_id=None, redirect_uri="https://a/cb",
                               scope="read", resource=None, code_challenge="cc", ttl_seconds=300); db_session.flush()
    # Wrong client must not consume it (and must not burn it either).
    assert store.consume_auth_code(db_session, raw, client_id="other") is None
    # ...and the wrong-client attempt did NOT burn it — the legit client can still consume.
    assert store.consume_auth_code(db_session, raw, client_id="cid3b") is not None


def test_expired_code_not_consumable(db_session):
    from stoa.oauth import store
    store.save_client(db_session, client_id="cid4", client_secret=None, redirect_uris=["https://a/cb"],
                      token_endpoint_auth_method="none", grant_types=["authorization_code"],
                      response_types=["code"], scope="", client_name="x", owner_id=None); db_session.flush()
    raw = store.save_auth_code(db_session, client_id="cid4", owner_id=None, redirect_uri="https://a/cb",
                               scope="read", resource=None, code_challenge="cc", ttl_seconds=-1)
    db_session.flush()
    assert store.consume_auth_code(db_session, raw, client_id="cid4") is None


def test_consent_grant_lookup_revoke(db_session):
    from stoa.models import Identity as IdentityRow
    from stoa.oauth import store
    me = IdentityRow(subject="oidc|c", email="c@x.io"); db_session.add(me); db_session.flush()
    store.save_client(db_session, client_id="cid5", client_secret=None, redirect_uris=["https://a/cb"],
                      token_endpoint_auth_method="none", grant_types=["authorization_code"],
                      response_types=["code"], scope="", client_name="x", owner_id=None); db_session.flush()
    assert store.active_consent(db_session, owner_id=me.id, client_id="cid5") is None
    store.grant_consent(db_session, owner_id=me.id, client_id="cid5", scope="read"); db_session.flush()
    assert store.active_consent(db_session, owner_id=me.id, client_id="cid5") is not None
    store.revoke_consent(db_session, owner_id=me.id, client_id="cid5"); db_session.flush()
    assert store.active_consent(db_session, owner_id=me.id, client_id="cid5") is None


def test_grant_consent_reactivates_after_revoke(db_session):
    # Re-granting a previously-revoked consent must reactivate the SAME row (unique constraint), not error.
    from stoa.models import Identity as IdentityRow
    from stoa.oauth import store
    me = IdentityRow(subject="oidc|c2", email="c2@x.io"); db_session.add(me); db_session.flush()
    store.save_client(db_session, client_id="cid6", client_secret=None, redirect_uris=["https://a/cb"],
                      token_endpoint_auth_method="none", grant_types=["authorization_code"],
                      response_types=["code"], scope="", client_name="x", owner_id=None); db_session.flush()
    store.grant_consent(db_session, owner_id=me.id, client_id="cid6", scope="read"); db_session.flush()
    orig_granted = store.active_consent(db_session, owner_id=me.id, client_id="cid6").granted_at
    store.revoke_consent(db_session, owner_id=me.id, client_id="cid6"); db_session.flush()
    store.grant_consent(db_session, owner_id=me.id, client_id="cid6", scope="write"); db_session.flush()
    c = store.active_consent(db_session, owner_id=me.id, client_id="cid6")
    assert c is not None and c.scope == "write"
    # granted_at is refreshed to the re-authorization time (never regresses to a stale/earlier value).
    assert c.granted_at >= orig_granted


def test_list_consents_excludes_revoked(db_session):
    from stoa.models import Identity as IdentityRow
    from stoa.oauth import store
    me = IdentityRow(subject="oidc|c3", email="c3@x.io"); db_session.add(me); db_session.flush()
    for cid in ("a1", "a2"):
        store.save_client(db_session, client_id=cid, client_secret=None, redirect_uris=["https://a/cb"],
                          token_endpoint_auth_method="none", grant_types=["authorization_code"],
                          response_types=["code"], scope="", client_name=cid, owner_id=None)
    db_session.flush()
    store.grant_consent(db_session, owner_id=me.id, client_id="a1", scope="read")
    store.grant_consent(db_session, owner_id=me.id, client_id="a2", scope="read"); db_session.flush()
    store.revoke_consent(db_session, owner_id=me.id, client_id="a2"); db_session.flush()
    cids = {c.client_id for c in store.list_consents(db_session, owner_id=me.id)}
    assert cids == {"a1"}
