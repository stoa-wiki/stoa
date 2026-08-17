def test_none_mode_resolves_implicit_owner(client_db):
    # With auth off, current_identity yields the implicit owner and everything works as today.
    r = client_db.get("/auth/me")
    assert r.status_code == 200
    assert r.json()["source"] == "none"
    assert r.json()["is_owner"] is True


def test_oidc_mode_unauthenticated_is_401(client_db, monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    r = client_db.get("/auth/me")
    assert r.status_code == 401


def test_create_app_boots_in_oidc_mode(monkeypatch):
    """Regression: build the REAL app in oidc mode so create_app() actually constructs Starlette's
    SessionMiddleware (needs `itsdangerous`, which Starlette doesn't pull in). The other oidc tests
    monkeypatch auth_mode on an ALREADY-built app, so they never exercise this path — a missing
    SessionMiddleware dep passed the whole suite but crashed the container at boot (exit 1, no logs)
    on the first real auth deploy. This builds it for real and fails if that dep regresses."""
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_issuer",
                        "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_test", raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_client_id", "testclient", raising=False)
    monkeypatch.setattr(deps._settings, "auth_session_secret", "x" * 40, raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_redirect_url",
                        "https://example.cloudfront.net/api/auth/callback", raising=False)
    from stoa.api.app import create_app
    app = create_app()  # must NOT raise (fail-closed validation passes; SessionMiddleware builds)
    assert app is not None


def test_proxy_mode_without_guard_headers_is_401(client_db, monkeypatch):
    # proxy mode + a trusted-IP guard configured, but the request carries no identity header and
    # the peer isn't trusted → fail-closed 401 (proves proxy branch doesn't silently fall through).
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "proxy", raising=False)
    monkeypatch.setattr(deps._settings, "auth_proxy_header", "X-Auth-Request-Email", raising=False)
    monkeypatch.setattr(deps._settings, "auth_trusted_proxy_ips", "10.0.0.0/8", raising=False)
    r = client_db.get("/auth/me")
    assert r.status_code == 401
    # reset so later tests/fixtures see none-mode
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_bogus_bearer_token_is_401_at_route(client_db, monkeypatch):
    # A garbage bearer (no cookie) in oidc mode must 401 at a real route — current_identity's bearer
    # branch must not authorize on a miss, and must not fall through to a phantom identity.
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    r = client_db.get("/auth/me", headers={"Authorization": "Bearer stoa_pat_totally-bogus"})
    assert r.status_code == 401
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_oidc_valid_session_cookie_resolves(client_db, monkeypatch):
    # A live session cookie resolves to the identity (proves the oidc happy path, not just the 401).
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    store = client_db._stoa_app.state.session_store
    sid = store.create(subject="oidc|me", email="me@x.io", display_name="Me")
    from stoa.auth.session import COOKIE_NAME
    client_db._c.cookies.set(COOKIE_NAME, sid)
    r = client_db.get("/auth/me")
    assert r.status_code == 200
    assert r.json()["email"] == "me@x.io" and r.json()["source"] == "oidc"
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
