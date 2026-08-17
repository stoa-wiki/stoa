"""Logout must clear the session cookie with the SAME attributes it was set with (red-team LOW).

The cookie is a "__Host-"-prefixed, Secure, HttpOnly, SameSite=Lax cookie. A delete-cookie whose
Set-Cookie doesn't mirror those flags can be ignored by strict browsers, leaving a stale (though
already server-revoked) cookie in place. This asserts the deletion Set-Cookie carries the flags.
"""

from stoa.api import deps
from stoa.auth.session import COOKIE_NAME


def test_logout_clears_cookie_with_matching_flags(client_db, monkeypatch):
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    # RP-initiated logout reads the (cached) IdP metadata; stub it so this cookie-flag test stays
    # deterministic + offline. Metadata without an end_session_endpoint + no Cognito fallback →
    # logout_url == "" (local-only), which is irrelevant to what this test protects (the cookie clear).
    from authlib.integrations.starlette_client import StarletteOAuth2App
    async def _md(self):
        return {"issuer": "x"}
    monkeypatch.setattr(StarletteOAuth2App, "load_server_metadata", _md, raising=True)
    store = client_db._stoa_app.state.session_store
    sid = store.create(subject="oidc|me", email="me@x.io", display_name="Me")
    client_db._c.cookies.set(COOKIE_NAME, sid)
    try:
        # /logout now returns 200 JSON {"logout_url"} (RP-initiated logout) instead of a 303 — the SPA
        # does the top-level nav. It's CSRF-protected, so a real browser sends X-CSRF-Token — supply
        # it here so we reach the logout body.
        r = client_db.post("/auth/logout",
                           headers={"Origin": "http://testserver", "X-CSRF-Token": store.csrf_for(sid)},
                           follow_redirects=False)
        assert r.status_code == 200
        set_cookie = r.headers.get("set-cookie", "")
        assert COOKIE_NAME in set_cookie
        low = set_cookie.lower()
        assert "secure" in low, "delete cookie must be Secure (matches __Host- contract)"
        assert "httponly" in low, "delete cookie must be HttpOnly"
        assert "samesite=lax" in low, "delete cookie must mirror SameSite=Lax"
        # Server-side revoke still happened regardless of the client cookie flags.
        assert store.lookup(sid) is None
    finally:
        client_db._c.cookies.clear()
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
