"""Rate limiting for the auth / OAuth endpoints.

The security-relevant proof is the /register 429 (open-DCR abuse surface, capped hardest). The rest
pins the token-bucket mechanics, the per-IP independence, the disabled/AS-off no-op, and the /login
dependency's 429 + Retry-After behavior.
"""

from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.testclient import TestClient

from stoa.api import deps
from stoa.api.app import create_app


# --- TokenBucket mechanics ---
def test_token_bucket_allows_then_blocks():
    from stoa.auth.ratelimit import TokenBucket
    b = TokenBucket(capacity=2, refill_per_sec=0)  # no refill → hard cap of 2
    assert b.allow("ip:1.2.3.4") is True
    assert b.allow("ip:1.2.3.4") is True
    assert b.allow("ip:1.2.3.4") is False       # third blocked
    assert b.allow("ip:5.6.7.8") is True         # a different key is independent


def test_token_bucket_refills():
    from stoa.auth.ratelimit import TokenBucket
    import time
    b = TokenBucket(capacity=1, refill_per_sec=1000.0)  # refills ~instantly
    assert b.allow("k") is True
    assert b.allow("k") is False
    time.sleep(0.01)  # 0.01s * 1000/s = 10 tokens
    assert b.allow("k") is True


# --- RateLimiter registry (built from settings) ---
def test_rate_limiter_surfaces_from_settings():
    from stoa.auth.ratelimit import RateLimiter
    from stoa.config import Settings
    # auth_mode != "none" so the limiter is ENABLED (none-mode parity gates it off, Fix #4).
    s = Settings(auth_mode="oidc", ratelimit_register_capacity=2,
                 ratelimit_register_refill_per_min=0.0)
    rl = RateLimiter(s)
    assert rl.check("register", "ip:a") is True
    assert rl.check("register", "ip:a") is True
    assert rl.check("register", "ip:a") is False   # capped at 2
    assert rl.check("register", "ip:b") is True      # per-key independent
    # An unknown surface fails OPEN (never lock out something we didn't mean to limit).
    assert rl.check("not-a-surface", "ip:a") is True


def test_rate_limiter_disabled_is_noop():
    from stoa.auth.ratelimit import RateLimiter
    from stoa.config import Settings
    s = Settings(ratelimit_enabled=False, ratelimit_register_capacity=1,
                 ratelimit_register_refill_per_min=0.0)
    rl = RateLimiter(s)
    for _ in range(10):
        assert rl.check("register", "ip:a") is True   # disabled → always allowed


# --- /register 429 after burst (the security-relevant integration proof) ---
def test_register_endpoint_429_after_burst(oauth_as_client):
    client, _factory = oauth_as_client   # AS-active TestClient (default register cap = 20)
    body = {"redirect_uris": ["https://c/cb"],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"]}
    saw_201 = False
    last = None
    for _ in range(30):                  # well past the 20 burst
        last = client.post("/register", json=body)
        saw_201 = saw_201 or last.status_code == 201
    assert saw_201, "expected some /register calls to succeed before the cap"
    assert last.status_code == 429
    assert "Retry-After" in last.headers


def test_register_429_ignores_spoofed_forwarded_headers(oauth_as_client):
    """Spoof-resistance (NOT cross-peer independence): a client cannot rotate X-Forwarded-For /
    X-Real-IP to escape its bucket, because the key is `request.client.host` (the peer as the app
    sees it), never a forwarded header. The TestClient holds that peer constant, so a once-exhausted
    surface stays 429 no matter what forwarded headers the attacker sends. (True per-peer independence
    is covered by the unit-level ip:a vs ip:b test above — behind the deployed ALB the app sees one
    peer, so this route-level test can only assert spoof-resistance, which is what it does.)"""
    client, _factory = oauth_as_client
    body = {"redirect_uris": ["https://c/cb"],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"]}
    # Exhaust the surface while sending one spoofed IP.
    last = None
    for _ in range(30):
        last = client.post("/register", json=body, headers={"X-Real-IP": "9.9.9.9"})
    assert last.status_code == 429
    # A DIFFERENT spoofed forwarded IP must NOT reset the bucket — same real peer → still throttled.
    assert client.post("/register", json=body,
                       headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 429


# --- AS-off / disabled: middleware doesn't touch normal requests ---
def test_non_as_mode_has_no_rate_limit(pg_url, monkeypatch):
    """Auth ON but AS OFF: /register isn't registered (404, not 429) and normal traffic to an
    existing endpoint is never throttled — the rate-limit middleware isn't even installed."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session, sessionmaker
    from stoa.models import Base

    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    for _k, _v in dict(auth_mode="oidc", auth_session_secret="x" * 32,
                       auth_oidc_issuer="https://issuer.example.com",
                       auth_oidc_client_id="testclient",  # boot guard B: legacy path needs a client id too
                       auth_public_origin="https://demo.example.com",
                       oauth_as_enabled=False).items():   # AS OFF
        monkeypatch.setattr(deps._settings, _k, _v, raising=False)
    monkeypatch.setattr("stoa.api.deps._session_factory", factory)
    app = create_app()
    c = TestClient(app)
    # /register isn't registered (AS off) → 404, and REPEATEDLY so — never a 429.
    for _ in range(30):
        r = c.post("/register", json={"redirect_uris": ["https://c/cb"]})
        assert r.status_code == 404
    engine.dispose()


# --- /login dependency: 429 + Retry-After when the login bucket is exhausted ---
def test_login_dep_429_when_bucket_exhausted():
    """Unit-test the login dep against a tiny-capacity limiter (avoids hammering the real /login
    route, which would drive a real OIDC redirect). Proves the 429 + Retry-After contract + keying."""
    from stoa.auth.ratelimit import RateLimiter, rate_limit
    from stoa.config import Settings
    s = Settings(auth_mode="oidc", ratelimit_login_capacity=1,
                 ratelimit_login_refill_per_min=0.0, ratelimit_retry_after_seconds=60)
    limiter = RateLimiter(s)
    dep = rate_limit("login")
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(rate_limiter=limiter)),
                          client=SimpleNamespace(host="1.2.3.4"))
    assert dep(req) is None            # first request: allowed (no exception)
    try:
        dep(req)                       # second: over the cap → 429
        raise AssertionError("expected HTTPException(429)")
    except HTTPException as exc:
        assert exc.status_code == 429
        assert exc.headers.get("Retry-After") == "60"
        assert "slow down" in exc.detail.lower()


def test_login_dep_noop_when_disabled():
    from stoa.auth.ratelimit import RateLimiter, rate_limit
    from stoa.config import Settings
    s = Settings(auth_mode="oidc", ratelimit_enabled=False, ratelimit_login_capacity=1,
                 ratelimit_login_refill_per_min=0.0)
    limiter = RateLimiter(s)
    dep = rate_limit("login")
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(rate_limiter=limiter)),
                          client=SimpleNamespace(host="1.2.3.4"))
    for _ in range(10):
        assert dep(req) is None        # disabled → never raises


def test_none_mode_disables_limiter_parity():
    """Fix #4 parity: in none-mode the limiter is OFF even with ratelimit_enabled=True, so the
    single-user path is byte-identical (a >burst run of GET /login 404s as before, never 429s)."""
    from stoa.auth.ratelimit import RateLimiter, rate_limit
    from stoa.config import Settings
    s = Settings(auth_mode="none", ratelimit_enabled=True, ratelimit_login_capacity=1,
                 ratelimit_login_refill_per_min=0.0)
    limiter = RateLimiter(s)
    assert limiter.enabled is False
    dep = rate_limit("login")
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(rate_limiter=limiter)),
                          client=SimpleNamespace(host="1.2.3.4"))
    for _ in range(10):
        assert dep(req) is None        # none-mode → never raises


def test_rate_limit_factory_rejects_unknown_surface():
    """Fix #2: a typo'd surface fails FAST at factory/build time, not silently-unlimited at runtime."""
    import pytest
    from stoa.auth.ratelimit import rate_limit
    with pytest.raises(AssertionError):
        rate_limit("signin")           # not in _SURFACES → boot-time failure
