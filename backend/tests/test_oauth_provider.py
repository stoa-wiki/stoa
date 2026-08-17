"""StoaOAuthProvider — the SDK OAuthAuthorizationServerProvider impl.

Async-test mechanism: the repo has NO async framework wired (no asyncio_mode, no anyio plugin,
no @pytest.mark.asyncio anywhere). The established suite convention (test_mcp_e2e.py,
test_mcp_auth.py) is a SYNC test function that drives each async call via asyncio.run(...).
We follow it — each `await x` becomes `asyncio.run(x)`.

Session harness: the provider opens a DB transaction per call via `session_scope(self._factory)`,
which commits + closes at the end. That would tear down the test's single shared `db_session`
transaction between calls. So the autouse fixture below patches `stoa.db.session_scope` to a
no-commit/no-close context manager yielding the shared `db_session`. This exercises the provider's
REAL logic (store calls, token minting, consume, rotate) against a live Postgres row set, replacing
ONLY the transaction boundary (commit/close is trivial plumbing that session_scope owns and is
tested elsewhere). Production code still calls the real `session_scope` (real commit path).
"""

from __future__ import annotations

import asyncio
import contextlib

import pytest


@pytest.fixture(autouse=True)
def _no_commit_session_scope(monkeypatch, db_session):
    """Make the provider's `session_scope(factory)` yield the shared test session without
    committing/closing it, so the test's single transaction survives across provider calls."""
    @contextlib.contextmanager
    def _scope(_factory):
        yield db_session

    monkeypatch.setattr("stoa.db.session_scope", _scope)


def _provider(db_session):
    from stoa.config import Settings
    from stoa.oauth.consent import ConsentStash
    from stoa.oauth.provider import StoaOAuthProvider

    class _F:  # a session_factory (unused once session_scope is patched, but kept for fidelity)
        def __call__(self):
            return db_session

    settings = Settings(oauth_as_enabled=True, auth_mode="oidc", auth_public_origin="https://demo")
    return StoaOAuthProvider(session_factory=_F(), settings=settings,
                             stash=ConsentStash(ttl_seconds=600))


def test_get_client_none_for_unknown(db_session):
    assert asyncio.run(_provider(db_session).get_client("nope")) is None


def test_register_then_get_client(db_session):
    from mcp.shared.auth import OAuthClientInformationFull
    p = _provider(db_session)
    info = OAuthClientInformationFull(client_id="cid", client_secret="sec",
                                      redirect_uris=["https://a/cb"],
                                      token_endpoint_auth_method="client_secret_post",
                                      grant_types=["authorization_code", "refresh_token"],
                                      response_types=["code"], client_name="ChatGPT")
    asyncio.run(p.register_client(info)); db_session.flush()
    got = asyncio.run(p.get_client("cid"))
    assert got is not None and got.client_name == "ChatGPT"


def test_register_no_scope_defaults_to_full_supported(db_session):
    # LIVE BUG (ChatGPT/Claude.ai): a DCR client that registers with NO scope ended up stored as
    # scope="" → the SDK's validate_scope allow-list was empty → /authorize?scope=read+write was
    # rejected invalid_scope instead of reaching consent. The fix defaults an empty/absent scope to
    # the AS's full supported set ("read write") so the client is allowed to REQUEST up to that; the
    # actual narrowing happens at consent + authorize_brain, not by rejecting the authorize request.
    from mcp.shared.auth import OAuthClientInformationFull
    from stoa.oauth.provider import SUPPORTED_SCOPES
    p = _provider(db_session)
    info = OAuthClientInformationFull(client_id="cid_noscope", redirect_uris=["https://a/cb"],
                                      token_endpoint_auth_method="none",
                                      grant_types=["authorization_code"], response_types=["code"])
    asyncio.run(p.register_client(info)); db_session.flush()
    got = asyncio.run(p.get_client("cid_noscope"))
    assert got is not None and got.scope == SUPPORTED_SCOPES == "read write"


def test_register_scope_read_preserves_client_narrowing(db_session):
    # A client that asks for only "read" keeps that narrowing — we don't widen it to the full set.
    from mcp.shared.auth import OAuthClientInformationFull
    p = _provider(db_session)
    info = OAuthClientInformationFull(client_id="cid_read", redirect_uris=["https://a/cb"],
                                      token_endpoint_auth_method="none",
                                      grant_types=["authorization_code"], response_types=["code"],
                                      scope="read")
    asyncio.run(p.register_client(info)); db_session.flush()
    got = asyncio.run(p.get_client("cid_read"))
    assert got is not None and got.scope == "read"


def test_register_scope_read_write_stored_verbatim(db_session):
    from mcp.shared.auth import OAuthClientInformationFull
    p = _provider(db_session)
    info = OAuthClientInformationFull(client_id="cid_rw", redirect_uris=["https://a/cb"],
                                      token_endpoint_auth_method="none",
                                      grant_types=["authorization_code"], response_types=["code"],
                                      scope="read write")
    asyncio.run(p.register_client(info)); db_session.flush()
    got = asyncio.run(p.get_client("cid_rw"))
    assert got is not None and got.scope == "read write"


def test_register_drops_unknown_scope(db_session):
    # An unrecognized scope must NEVER be persisted (it would poison the SDK allow-list). "read admin"
    # → only the recognized "read" is stored; "admin" is dropped.
    from mcp.shared.auth import OAuthClientInformationFull
    p = _provider(db_session)
    info = OAuthClientInformationFull(client_id="cid_junk", redirect_uris=["https://a/cb"],
                                      token_endpoint_auth_method="none",
                                      grant_types=["authorization_code"], response_types=["code"],
                                      scope="read admin")
    asyncio.run(p.register_client(info)); db_session.flush()
    got = asyncio.run(p.get_client("cid_junk"))
    assert got is not None and got.scope == "read"


def test_register_truncates_overlong_client_name(db_session):
    # Re-attack follow-up: client_name is String(255). A DCR body with an over-long client_name
    # (the endpoint is unauthenticated + open) must NOT poison the transaction into a raw 500 — the
    # cosmetic display label is TRUNCATED to the column width so the client still onboards.
    from mcp.shared.auth import OAuthClientInformationFull
    p = _provider(db_session)
    info = OAuthClientInformationFull(client_id="cidlong", client_secret="sec",
                                      redirect_uris=["https://a/cb"],
                                      token_endpoint_auth_method="client_secret_post",
                                      grant_types=["authorization_code", "refresh_token"],
                                      response_types=["code"], client_name="Z" * 300)
    asyncio.run(p.register_client(info)); db_session.flush()
    got = asyncio.run(p.get_client("cidlong"))
    assert got is not None
    assert got.client_name is not None and len(got.client_name) == 255
    assert got.client_name == "Z" * 255
    # public-only invariant still holds — no secret persisted, method coerced to "none".
    assert got.client_secret is None
    assert got.token_endpoint_auth_method == "none"


def test_register_rejects_non_https_non_loopback_redirect(db_session):
    from mcp.server.auth.provider import RegistrationError
    from mcp.shared.auth import OAuthClientInformationFull
    p = _provider(db_session)
    bad = OAuthClientInformationFull(client_id="cid", redirect_uris=["http://evil.example/cb"],
                                     token_endpoint_auth_method="none",
                                     grant_types=["authorization_code"], response_types=["code"])
    with pytest.raises(RegistrationError):
        asyncio.run(p.register_client(bad))


def test_register_allows_loopback_http(db_session):
    from mcp.shared.auth import OAuthClientInformationFull
    p = _provider(db_session)
    info = OAuthClientInformationFull(client_id="cli", redirect_uris=["http://127.0.0.1:33418/cb"],
                                      token_endpoint_auth_method="none",
                                      grant_types=["authorization_code"], response_types=["code"])
    asyncio.run(p.register_client(info)); db_session.flush()
    assert asyncio.run(p.get_client("cli")) is not None


def test_authorize_returns_consent_url_and_stashes(db_session):
    from mcp.server.auth.provider import AuthorizationParams
    from mcp.shared.auth import OAuthClientInformationFull
    from pydantic import AnyUrl
    p = _provider(db_session)
    asyncio.run(p.register_client(OAuthClientInformationFull(
        client_id="cid", redirect_uris=["https://a/cb"], token_endpoint_auth_method="none",
        grant_types=["authorization_code"], response_types=["code"], client_name="ChatGPT")))
    db_session.flush()
    client = asyncio.run(p.get_client("cid"))
    url = asyncio.run(p.authorize(client, AuthorizationParams(
        state="xyz", scopes=["read"], code_challenge="cc", redirect_uri=AnyUrl("https://a/cb"),
        redirect_uri_provided_explicitly=True, resource="https://demo/mcp")))
    assert "/oauth/consent/" in url
    rid = url.rstrip("/").rsplit("/", 1)[-1]
    pa = p.stash.get(rid)
    assert pa is not None and pa.client_id == "cid" and pa.state == "xyz" and pa.code_challenge == "cc"


def test_authorize_defaults_absent_scope_to_registered(db_session):
    # LIVE BUG (Claude.ai ingest read-only): Claude's /authorize omits `scope`, so the SDK passes
    # AuthorizationParams.scopes=None. The pre-fix broker did " ".join(params.scopes or []) → "" →
    # the pending/consent/token scope was EMPTY → read-only token → writes blocked. The fix defaults
    # an absent request scope to the CLIENT's registered scope ("read write" for a DCR client). Here
    # the stashed PendingAuth must carry the client's full registered "read write", NOT empty.
    from mcp.server.auth.provider import AuthorizationParams
    from mcp.shared.auth import OAuthClientInformationFull
    from pydantic import AnyUrl
    p = _provider(db_session)
    asyncio.run(p.register_client(OAuthClientInformationFull(
        client_id="cid_claude", redirect_uris=["https://a/cb"], token_endpoint_auth_method="none",
        grant_types=["authorization_code"], response_types=["code"], scope="read write")))
    db_session.flush()
    client = asyncio.run(p.get_client("cid_claude"))
    assert client is not None and client.scope == "read write"
    # scopes=None mirrors the SDK's validate_scope(None) result when the client omits scope.
    url = asyncio.run(p.authorize(client, AuthorizationParams(
        state="s", scopes=None, code_challenge="cc", redirect_uri=AnyUrl("https://a/cb"),
        redirect_uri_provided_explicitly=True, resource="https://demo/mcp")))
    rid = url.rstrip("/").rsplit("/", 1)[-1]
    pa = p.stash.get(rid)
    assert pa is not None and pa.scope == "read write", pa


def test_authorize_keeps_explicit_requested_scope(db_session):
    # When the client DID send a scope, the broker must NOT override it — a client that requests only
    # "read" (a subset of its registered "read write") keeps exactly "read".
    from mcp.server.auth.provider import AuthorizationParams
    from mcp.shared.auth import OAuthClientInformationFull
    from pydantic import AnyUrl
    p = _provider(db_session)
    asyncio.run(p.register_client(OAuthClientInformationFull(
        client_id="cid_explicit", redirect_uris=["https://a/cb"], token_endpoint_auth_method="none",
        grant_types=["authorization_code"], response_types=["code"], scope="read write")))
    db_session.flush()
    client = asyncio.run(p.get_client("cid_explicit"))
    url = asyncio.run(p.authorize(client, AuthorizationParams(
        state="s", scopes=["read"], code_challenge="cc", redirect_uri=AnyUrl("https://a/cb"),
        redirect_uri_provided_explicitly=True, resource="https://demo/mcp")))
    rid = url.rstrip("/").rsplit("/", 1)[-1]
    pa = p.stash.get(rid)
    assert pa is not None and pa.scope == "read", pa


def test_exchange_code_mints_tokens_and_is_single_use(db_session):
    from stoa.models import Identity as IdentityRow, OAuthClient
    from stoa.oauth import store
    me = IdentityRow(subject="oidc|o", email="o@x.io", is_owner=True); db_session.add(me)
    db_session.add(OAuthClient(client_id="cid", redirect_uris=["https://a/cb"])); db_session.flush()
    raw = store.save_auth_code(db_session, client_id="cid", owner_id=me.id, redirect_uri="https://a/cb",
                               scope="read", resource="https://demo/mcp", code_challenge="cc",
                               ttl_seconds=300); db_session.flush()
    p = _provider(db_session)
    client = asyncio.run(p.get_client("cid"))
    ac = asyncio.run(p.load_authorization_code(client, raw))
    assert ac is not None and ac.subject == str(me.id) and ac.code_challenge == "cc"
    tok = asyncio.run(p.exchange_authorization_code(client, ac)); db_session.flush()
    assert tok.access_token and tok.refresh_token and tok.token_type == "Bearer"
    # code consumed → second load returns None
    assert asyncio.run(p.load_authorization_code(client, raw)) is None


def test_refresh_exchange_rotates(db_session):
    from stoa.models import Identity as IdentityRow, OAuthClient
    from stoa.oauth.tokens import issue_token_pair
    me = IdentityRow(subject="oidc|o2", email="o2@x.io", is_owner=True); db_session.add(me)
    db_session.add(OAuthClient(client_id="cid", redirect_uris=["https://a/cb"])); db_session.flush()
    pair = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                            resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    p = _provider(db_session)
    client = asyncio.run(p.get_client("cid"))
    rt = asyncio.run(p.load_refresh_token(client, pair.refresh_token))
    assert rt is not None and rt.subject == str(me.id)
    newtok = asyncio.run(p.exchange_refresh_token(client, rt, [])); db_session.flush()
    assert newtok.access_token and newtok.refresh_token
    # old refresh rotated out
    assert asyncio.run(p.load_refresh_token(client, pair.refresh_token)) is None


def test_refresh_exchange_cannot_widen_scope(db_session):
    # Review-pinned: a refresh exchange MUST NOT widen scope beyond the original grant.
    from mcp.server.auth.provider import TokenError
    from stoa.models import Identity as IdentityRow, OAuthClient
    from stoa.oauth.tokens import issue_token_pair
    me = IdentityRow(subject="oidc|o3", email="o3@x.io", is_owner=True); db_session.add(me)
    db_session.add(OAuthClient(client_id="cid", redirect_uris=["https://a/cb"])); db_session.flush()
    pair = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                            resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    p = _provider(db_session)
    client = asyncio.run(p.get_client("cid"))
    rt = asyncio.run(p.load_refresh_token(client, pair.refresh_token))
    # requesting "write" when only "read" was granted must be rejected
    with pytest.raises(TokenError):
        asyncio.run(p.exchange_refresh_token(client, rt, ["write"]))


def test_load_access_token_resolves_oauth_only(db_session):
    from stoa.models import Identity as IdentityRow, OAuthClient
    from stoa.oauth.tokens import issue_token_pair
    me = IdentityRow(subject="oidc|o4", email="o4@x.io", is_owner=True); db_session.add(me)
    db_session.add(OAuthClient(client_id="cid", redirect_uris=["https://a/cb"])); db_session.flush()
    pair = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                            resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    p = _provider(db_session)
    at = asyncio.run(p.load_access_token(pair.access_token))
    assert at is not None and at.subject == "oidc|o4" and at.resource == "https://demo/mcp"
    # a refresh token is NOT a valid access token
    assert asyncio.run(p.load_access_token(pair.refresh_token)) is None


def test_load_access_token_accepts_pat(db_session):
    # Restore PAT-at-/mcp when the AS is ON: a hand-minted PAT (kind "pat") presented as
    # a Bearer at /mcp must resolve via the AS-active RS verifier (provider.load_access_token), mirroring
    # StoaTokenVerifier's dual acceptance. PRE-FIX this returned None (kind != "oauth_access"), so every
    # header-only client (Amazon Quick, any MCP client that can't do OAuth but can set an Authorization
    # header) was 401'd at /mcp. The returned AccessToken carries the PAT's identity + scope; a PAT has
    # no client_id ("") and no audience (resource None — it is NOT audience-bound).
    from stoa.auth.tokens import mint_token
    from stoa.models import Identity as IdentityRow
    me = IdentityRow(subject="oidc|pat", email="pat@x.io", is_owner=True)
    db_session.add(me); db_session.flush()
    raw, _ = mint_token(db_session, me.id, name="quick", scope="write"); db_session.flush()
    p = _provider(db_session)
    at = asyncio.run(p.load_access_token(raw))
    assert at is not None and at.subject == "oidc|pat"
    assert at.scopes == ["write"]      # the PAT's scope carries through verbatim
    assert at.client_id == ""          # a PAT has no OAuth client
    assert at.resource is None         # a PAT carries no RFC 8707 audience


def test_load_access_token_rejects_refresh_and_unknown_kind(db_session):
    # Fail-closed ALLOWLIST: load_access_token accepts ONLY {"oauth_access", "pat"}. A refresh token is
    # NEVER an RS bearer (it belongs at the AS /token endpoint), and an unknown/future kind (a device-code
    # or service token added later) must NOT silently authenticate now that we widened acceptance to PATs.
    from stoa.auth.tokens import mint_token
    from stoa.models import Identity as IdentityRow
    from stoa.oauth.tokens import issue_token_pair
    me = IdentityRow(subject="oidc|rk", email="rk@x.io", is_owner=True)
    db_session.add(me); db_session.flush()
    pair = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                            resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    # A refresh token presented as an RS bearer → rejected.
    assert asyncio.run(_provider(db_session).load_access_token(pair.refresh_token)) is None
    # An unknown/future kind → rejected (allowlist, not denylist).
    raw, row = mint_token(db_session, me.id, name="future", scope="read")
    row.kind = "future"; db_session.flush()
    assert asyncio.run(_provider(db_session).load_access_token(raw)) is None


def test_load_access_token_rejects_revoked_and_expired_pat(db_session):
    # The revoked/expired checks apply to a PAT just as they do to an oauth_access token: a revoked PAT
    # and an expired PAT (past expires_at) both fail closed at the RS.
    from datetime import datetime, timedelta, timezone
    from stoa.auth.tokens import mint_token
    from stoa.models import Identity as IdentityRow
    me = IdentityRow(subject="oidc|re", email="re@x.io", is_owner=True)
    db_session.add(me); db_session.flush()
    raw_rev, row_rev = mint_token(db_session, me.id, name="rev", scope="read")
    row_rev.revoked_at = datetime.now(timezone.utc); db_session.flush()
    raw_exp, _ = mint_token(db_session, me.id, name="exp", scope="read",
                            expires_at=datetime.now(timezone.utc) - timedelta(hours=1)); db_session.flush()
    p = _provider(db_session)
    assert asyncio.run(p.load_access_token(raw_rev)) is None
    assert asyncio.run(p.load_access_token(raw_exp)) is None
