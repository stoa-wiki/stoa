"""Regression tests for the MCP transport-security (DNS-rebinding) Host/Origin allowlist.

The deployed /mcp endpoint returned 421 Misdirected Request intermittently behind CloudFront->ALB:
the MCP SDK's FastMCP defaults DNS-rebinding protection ON with a LOCALHOST-ONLY allowlist
(allowed_hosts=['127.0.0.1:*','localhost:*','[::1]:*']). Behind a proxy/CDN the Host header the app
receives is NOT localhost (the ALB DNS / a forwarded host), so the SDK's TransportSecurityMiddleware
rejects it with 421 before auth even runs. build_mcp_server set NO transport_security, inheriting
that localhost-only default.

The fix: a STOA_MCP_ALLOWED_HOSTS config wired into build_mcp_server. Empty (local dev) preserves
the SDK's safe localhost-only default; a value sets an explicit allowlist; "*" turns the redundant
Host check off (acceptable ONLY because CloudFront X-Origin-Verify + the ALB SG + PAT auth already
gate the endpoint). These tests pin all three behaviors plus the behavioral proof (a non-localhost
Host must NOT 421) that the localhost-only smoke test could never have caught.
"""

from fastapi.testclient import TestClient

from stoa.api import deps
from stoa.api.app import create_app
from stoa.config import Settings
from stoa.providers.llm import FakeLLM


# --- Build-level tests: what transport_security does build_mcp_server hand to FastMCP? ---------

def test_default_no_transport_security_localhost_only():
    # Empty STOA_MCP_ALLOWED_HOSTS (the default / local-dev path): build_mcp_server must NOT override
    # transport_security, so FastMCP keeps its safe localhost-only auto-enabled default. Proves local
    # dev / stdio is byte-identical to before the fix.
    from stoa.mcp.server import build_mcp_server

    settings = Settings()
    assert settings.mcp_allowed_hosts == ""  # the shipped default
    mcp = build_mcp_server(settings=settings, session_factory=None, providers=None,
                           with_http_auth=False)
    ts = mcp.settings.transport_security
    assert ts is not None and ts.enable_dns_rebinding_protection is True
    # The SDK's localhost-only default (what preserves local dev) — we did not widen it.
    assert "localhost:*" in ts.allowed_hosts
    assert "127.0.0.1:*" in ts.allowed_hosts
    # And we did NOT let a non-localhost host in.
    assert "*" not in ts.allowed_hosts


def test_configured_allowed_hosts_are_set(monkeypatch):
    # A non-empty, non-"*" value → protection stays ON with exactly the configured hosts allowlisted.
    from stoa.mcp.server import build_mcp_server

    settings = Settings()
    monkeypatch.setattr(settings, "mcp_allowed_hosts",
                        "myhost.example.com,myhost.example.com:*", raising=False)
    mcp = build_mcp_server(settings=settings, session_factory=None, providers=None,
                           with_http_auth=False)
    ts = mcp.settings.transport_security
    assert ts is not None
    assert ts.enable_dns_rebinding_protection is True
    assert "myhost.example.com" in ts.allowed_hosts
    assert "myhost.example.com:*" in ts.allowed_hosts
    # The localhost-only default must have been replaced by our explicit allowlist, not merged with
    # some stray non-configured host.
    assert "localhost:*" not in ts.allowed_hosts
    # Origins are derived (http+https) so the SDK's Origin check also accepts these hosts.
    assert any("myhost.example.com" in o for o in ts.allowed_origins)
    assert any(o.startswith("https://") for o in ts.allowed_origins)


def test_wildcard_disables_host_check(monkeypatch):
    # "*" is the explicit escape hatch: turn the redundant Host check OFF (the CloudFront X-Origin-
    # Verify secret + ALB SG + PAT auth are the real gate). enable_dns_rebinding_protection is False.
    from stoa.mcp.server import build_mcp_server

    settings = Settings()
    monkeypatch.setattr(settings, "mcp_allowed_hosts", "*", raising=False)
    mcp = build_mcp_server(settings=settings, session_factory=None, providers=None,
                           with_http_auth=False)
    ts = mcp.settings.transport_security
    assert ts is not None
    assert ts.enable_dns_rebinding_protection is False


def test_wildcard_tolerates_whitespace(monkeypatch):
    # Operators / the CDK may pass " * " or "*," — the wildcard escape hatch must still trigger, not
    # be misread as a literal host allowlist (which would 421 everything again).
    from stoa.mcp.server import build_mcp_server

    for raw in (" * ", "*,", " *, "):
        settings = Settings()
        monkeypatch.setattr(settings, "mcp_allowed_hosts", raw, raising=False)
        mcp = build_mcp_server(settings=settings, session_factory=None, providers=None,
                               with_http_auth=False)
        ts = mcp.settings.transport_security
        assert ts is not None and ts.enable_dns_rebinding_protection is False, f"raw={raw!r}"


def test_wildcard_anywhere_in_list_disables_host_check(monkeypatch):
    # V2 hardening: a bare "*" ANYWHERE in the list is the allow-all escape hatch (wildcard-wins
    # allowlist semantics), not just when "*" is the SOLE element. Rationale: if the operator wrote
    # a bare "*" element they intend allow-all — and the SDK's _validate_host treats a LITERAL "*" as
    # an exact-match string (NOT a wildcard; only ":*"-suffixed entries wildcard), so building an
    # allowlist that merely CONTAINS "*" would match nothing → 421 every real request (a fail-closed
    # availability bug). So "*,extra"/"extra,*"/" *, other " must ALL disable the Host check.
    from stoa.mcp.server import build_mcp_server

    for raw in ("*,extra", "extra,*", " *, other "):
        settings = Settings()
        monkeypatch.setattr(settings, "mcp_allowed_hosts", raw, raising=False)
        mcp = build_mcp_server(settings=settings, session_factory=None, providers=None,
                               with_http_auth=False)
        ts = mcp.settings.transport_security
        assert ts is not None and ts.enable_dns_rebinding_protection is False, f"raw={raw!r}"


# --- Behavioral test: the regression the localhost-only smoke test MISSED --------------------
#
# Mount the real app (as tests/test_mcp_mount.py does) and POST /mcp/ with a VALID PAT + a
# NON-LOCALHOST Host header, exactly like CloudFront->ALB forwards to an authenticated MCP client.
#
# WHY A VALID PAT IS REQUIRED (verified against the SDK source): the SDK's Host check
# (TransportSecurityMiddleware.validate_request → 421) runs INSIDE the StreamableHTTP transport,
# which sits BEHIND the auth wrapper (RequireAuthMiddleware). So a no-bearer request is 401'd by auth
# BEFORE the Host check ever runs — the 421 only surfaces for a request that PASSES auth and then
# hits a non-localhost Host. That is exactly the deployed pattern ("421 intermittent among
# mostly-401s": the 401s are unauthenticated probes, the 421s are authenticated clients whose
# forwarded Host wasn't localhost). A no-bearer test would 401 in every config and prove nothing.
#
# These tests seed a real write-scoped PAT into deps._session_factory (the same DB the mounted
# server's StoaTokenVerifier reads), so the request authenticates and reaches the Host check.

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from stoa.models import Base, Identity as IdentityRow
from stoa.auth.tokens import mint_token


@pytest.fixture()
def mounted_test_db(pg_url, monkeypatch):
    """Point the MCP mount's session_factory at the test DB (NEVER the runtime `stoa` DB).

    create_app() builds the MCP server with deps._session_factory (bound at import to Settings() =
    the runtime DB). The mount doesn't honor FastAPI dependency overrides, so we monkeypatch
    deps._session_factory (and _settings.database_url, for parity) to a freshly-created test engine,
    exactly as conftest's client_db does for the API. Yields the factory so tests can seed a PAT into
    the SAME DB the mounted StoaTokenVerifier reads."""
    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    monkeypatch.setattr(deps, "_session_factory", factory, raising=False)
    monkeypatch.setattr(deps._settings, "database_url", pg_url, raising=False)
    yield factory
    engine.dispose()


def _lifespan_client(app):
    """A TestClient as a context manager so the app lifespan (and thus the MCP session manager) runs
    — required for any request routed into /mcp. Mirrors tests/test_mcp_mount.py."""
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[""])
    return TestClient(app)


def _configure_auth(monkeypatch):
    # oidc mode so the mount wires HTTP auth (with_http_auth) — the same posture as the deploy.
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    monkeypatch.setattr(deps._settings, "auth_session_secret", "x" * 32, raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_issuer", "https://issuer.example.com",
                        raising=False)
    # boot guard B builds the provider registry at boot → the legacy path needs a client id too.
    monkeypatch.setattr(deps._settings, "auth_oidc_client_id", "testclient", raising=False)


def _seed_pat(factory) -> str:
    """Mint a write-scoped PAT into `factory` (the same factory the mounted server's
    StoaTokenVerifier uses). Returns the raw bearer."""
    with factory() as s:
        me = IdentityRow(subject="oidc|hosttest", email="host@x.io", is_owner=True)
        s.add(me)
        s.flush()
        raw, _row = mint_token(s, me.id, name="host-regression", scope="write")
        s.commit()
    return raw


def _post_mcp_with_host(host: str, bearer: str | None):
    headers = {
        "Host": host,
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if bearer is not None:
        headers["Authorization"] = f"Bearer {bearer}"
    app = create_app()
    with _lifespan_client(app) as c:
        return c.post("/mcp/", headers=headers,
                      json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})


def test_authed_non_localhost_host_is_421_with_localhost_only_default(mounted_test_db, monkeypatch):
    # PROVES THE BUG. With the SDK localhost-only default (empty STOA_MCP_ALLOWED_HOSTS), an
    # AUTHENTICATED POST to /mcp/ carrying a non-localhost Host (what CloudFront->ALB forwards) is
    # rejected 421 by the SDK's transport-security middleware — exactly the deployed failure. Green
    # today (documents the bug) and stays green after the fix (empty-config = unchanged local-dev
    # default). Paired "what was broken" companion to the fixed-behavior tests below.
    _configure_auth(monkeypatch)
    bearer = _seed_pat(mounted_test_db)
    r = _post_mcp_with_host("d123.cloudfront.net", bearer)
    assert r.status_code == 421, f"expected 421 (localhost-only bug), got {r.status_code}: {r.text}"


def test_authed_non_localhost_host_not_421_when_wildcard(mounted_test_db, monkeypatch):
    # THE REGRESSION GUARD. With STOA_MCP_ALLOWED_HOSTS="*" (what the deployed/proxied edition sets),
    # an authenticated POST with a non-localhost Host is NOT 421 — the SDK Host check no longer
    # rejects the forwarded Host, so the request proceeds into the tool transport. FAILS today (421),
    # passes on the fix. This is precisely the proxied-Host path the localhost-only smoke test never
    # exercised.
    _configure_auth(monkeypatch)
    monkeypatch.setattr(deps._settings, "mcp_allowed_hosts", "*", raising=False)
    bearer = _seed_pat(mounted_test_db)
    r = _post_mcp_with_host("d123.cloudfront.net", bearer)
    assert r.status_code != 421, f"proxied Host still 421 with allow-any configured: {r.status_code}"


def test_authed_non_localhost_host_not_421_when_host_allowlisted(mounted_test_db, monkeypatch):
    # Same guard for the PRECISE allowlist path (not just "*"): allowlisting the forwarded host by
    # name also lets an authenticated request through, never 421. Proves the explicit-allowlist
    # branch works end-to-end, not only the wildcard escape hatch.
    _configure_auth(monkeypatch)
    monkeypatch.setattr(deps._settings, "mcp_allowed_hosts",
                        "d123.cloudfront.net,d123.cloudfront.net:*", raising=False)
    bearer = _seed_pat(mounted_test_db)
    r = _post_mcp_with_host("d123.cloudfront.net", bearer)
    assert r.status_code != 421, f"allowlisted Host still 421: {r.status_code}"


def test_no_bearer_non_localhost_host_still_401(mounted_test_db, monkeypatch):
    # Belt-and-suspenders: allowing the Host through does NOT weaken auth — a no-bearer request with
    # an allowed non-localhost Host still 401s (auth wrapper runs first). Guards against a fix that
    # accidentally relaxes the auth gate along with the Host gate.
    _configure_auth(monkeypatch)
    monkeypatch.setattr(deps._settings, "mcp_allowed_hosts", "*", raising=False)
    r = _post_mcp_with_host("d123.cloudfront.net", bearer=None)
    assert r.status_code == 401, f"expected 401 (auth still enforced), got {r.status_code}"


# --- V3: DB-FREE behavioral guards (run even with no Postgres) --------------------------------
#
# The four behavioral tests above take `mounted_test_db` → `pg_url`, which pytest.skips when no
# Postgres is reachable. On a CI box without Docker the real-fix-behavior proofs SKIP while the suite
# stays green — so the actual 421-fix behavior goes unverified there. These two tests reproduce the
# Host-check behavior WITHOUT a DB, so the regression guard runs everywhere.
#
# How they stay DB-free: they use auth_mode="none". In none-mode create_app() builds with no DB or
# auth secrets (validate_auth_config skips every check when auth_mode == "none"), and there is NO
# RequireAuthMiddleware — so a no-bearer POST reaches the SDK's transport Host check directly. The
# Host check runs BEFORE any tool body, and tools/list returns static ToolManager metadata, so the
# request never touches the session_factory. We assert only on the Host-check outcome (421 vs not).


def _configure_none_mode(monkeypatch):
    # none-mode: unauthenticated mount, no RequireAuthMiddleware in front of the transport, so a
    # no-bearer POST reaches the Host check directly. validate_auth_config requires nothing here.
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_none_mode_empty_allowlist_non_localhost_host_is_421(monkeypatch):
    # DB-FREE. Empty STOA_MCP_ALLOWED_HOSTS in none-mode: the SDK's localhost-only default rejects a
    # non-localhost Host (what CloudFront->ALB forwards) with 421 at the transport, no bearer needed.
    # Documents the safe default (passes today and would pass pre-fix too). Its "* → not 421" sibling
    # below is the regression guard that actually exercises the hotfix.
    _configure_none_mode(monkeypatch)
    monkeypatch.setattr(deps._settings, "mcp_allowed_hosts", "", raising=False)
    r = _post_mcp_with_host("d123.cloudfront.net", bearer=None)
    assert r.status_code == 421, f"expected 421 (localhost-only default), got {r.status_code}: {r.text}"


def test_none_mode_wildcard_non_localhost_host_not_421(monkeypatch):
    # DB-FREE REGRESSION GUARD. With STOA_MCP_ALLOWED_HOSTS="*" in none-mode, the non-localhost Host
    # is NOT rejected 421 — the request passes the Host check and reaches the transport (which, with
    # no session id, answers a non-421 status like 400 "Missing session ID"). Assert != 421 (not a
    # hard-coded 400), matching the wildcard behavioral test's style. This is the DB-free proof of the
    # hotfix: revert the "*" branch in build_mcp_server and this test 421s.
    _configure_none_mode(monkeypatch)
    monkeypatch.setattr(deps._settings, "mcp_allowed_hosts", "*", raising=False)
    r = _post_mcp_with_host("d123.cloudfront.net", bearer=None)
    assert r.status_code != 421, f"proxied Host still 421 with allow-any configured: {r.status_code}"
