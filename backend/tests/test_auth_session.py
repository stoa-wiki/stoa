import time

from stoa.auth.session import SessionStore


def test_session_create_lookup_revoke():
    store = SessionStore(idle_seconds=100, absolute_seconds=1000)
    sid = store.create(subject="oidc|abc", email="a@x.io")
    assert store.lookup(sid).subject == "oidc|abc"
    store.revoke(sid)
    assert store.lookup(sid) is None


def test_session_idle_timeout():
    store = SessionStore(idle_seconds=0, absolute_seconds=1000)
    sid = store.create(subject="s", email="e")
    time.sleep(0.01)
    assert store.lookup(sid) is None  # idle-expired


def test_identity_from_userinfo():
    from stoa.auth.oidc import identity_from_userinfo

    # 4-tuple now: (subject, email, display_name, email_verified). Absent email_verified → False.
    assert identity_from_userinfo({"sub": "x", "email": "e@x", "name": "N"}) == ("x", "e@x", "N", False)
    assert identity_from_userinfo(
        {"sub": "x", "email": "e@x", "name": "N", "email_verified": True}) == ("x", "e@x", "N", True)
    # Fail-closed string coercion: a JSON-string "false" must NOT read as verified (bool("false")==True
    # would be an account-takeover footgun); "true"/"1" do read as verified.
    assert identity_from_userinfo({"sub": "x", "email_verified": "false"})[3] is False
    assert identity_from_userinfo({"sub": "x", "email_verified": "true"})[3] is True
    assert identity_from_userinfo({"sub": "x", "email_verified": "1"})[3] is True
