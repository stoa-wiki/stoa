import uuid
import pytest


def _seed_owner_and_brain(db_session):
    from stoa.models import Identity as IdentityRow, Brain
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True)
    db_session.add(me); db_session.flush()
    brain = Brain(name="research", owner_id=me.id)
    db_session.add(brain); db_session.flush()
    return me, brain


def test_stdio_identity_is_implicit_owner(db_session):
    # stdio (no bearer) in none-mode → the implicit owner; a request-shim with empty headers.
    from stoa.mcp.auth import identity_and_request_for
    from stoa.config import Settings
    ident, req = identity_and_request_for(Settings(), db_session, bearer=None)
    assert ident.source == "none" and ident.is_owner is True
    assert req.headers.get("authorization", "") == ""


def test_http_valid_pat_resolves_identity(db_session, monkeypatch):
    from stoa.mcp.auth import identity_and_request_for
    from stoa.auth.tokens import mint_token
    from stoa.config import Settings
    me, _ = _seed_owner_and_brain(db_session)
    raw, _row = mint_token(db_session, me.id, name="mcp", scope="read"); db_session.flush()
    settings = Settings(); monkeypatch.setattr(settings, "auth_mode", "oidc", raising=False)
    ident, req = identity_and_request_for(settings, db_session, bearer=raw)
    assert ident.source == "token" and ident.subject == "oidc|me"
    assert req.headers.get("authorization") == f"Bearer {raw}"


def test_http_unknown_pat_is_unauthenticated(db_session, monkeypatch):
    from stoa.mcp.auth import identity_and_request_for, MCPAuthError
    from stoa.config import Settings
    settings = Settings(); monkeypatch.setattr(settings, "auth_mode", "oidc", raising=False)
    with pytest.raises(MCPAuthError):
        identity_and_request_for(settings, db_session, bearer="stoa_pat_nope")


def test_http_missing_bearer_is_unauthenticated(monkeypatch):
    # non-none mode + no bearer → MCPAuthError, BEFORE any DB access (fail-closed spine).
    # No db_session fixture on purpose: the guard must raise before touching the session.
    from stoa.mcp.auth import identity_and_request_for, MCPAuthError
    from stoa.config import Settings
    settings = Settings(); monkeypatch.setattr(settings, "auth_mode", "oidc", raising=False)
    with pytest.raises(MCPAuthError):
        identity_and_request_for(settings, None, bearer=None)


def test_token_verifier_accepts_live_pat_rejects_bad(db_session):
    import anyio
    from stoa.mcp.auth import StoaTokenVerifier
    from stoa.auth.tokens import mint_token
    from stoa.models import Identity as IdentityRow
    me = IdentityRow(subject="oidc|v", email="v@x.io", is_owner=True)
    db_session.add(me); db_session.flush()
    raw, _ = mint_token(db_session, me.id, name="v", scope="read"); db_session.flush()

    factory = lambda: db_session  # noqa: E731 — hand the verifier this session for the test
    verifier = StoaTokenVerifier(session_factory=factory)
    ok = anyio.run(verifier.verify_token, raw)
    assert ok is not None and "read" in ok.scopes and ok.subject == "oidc|v"
    assert anyio.run(verifier.verify_token, "stoa_pat_nope") is None


def _verifier_session_scope(monkeypatch, db_session):
    """Patch stoa.db.session_scope so StoaTokenVerifier's `with session_scope(factory)` yields the
    shared test session without committing/closing it (mirrors test_oauth_provider.py)."""
    import contextlib

    @contextlib.contextmanager
    def _scope(_factory):
        yield db_session

    monkeypatch.setattr("stoa.db.session_scope", _scope)


def test_token_verifier_audience_match_and_mismatch(db_session, monkeypatch):
    # Requirement B (PINNED): the RS-only StoaTokenVerifier binds an oauth_access token to THIS
    # resource's audience. A token minted for the server's resource resolves; one minted for a
    # DIFFERENT audience is rejected (return None) even though it's a live, valid oauth_access token.
    import anyio
    from stoa.mcp.auth import StoaTokenVerifier
    from stoa.models import Identity as IdentityRow
    from stoa.oauth.tokens import issue_token_pair
    _verifier_session_scope(monkeypatch, db_session)
    me = IdentityRow(subject="oidc|aud", email="aud@x.io", is_owner=True)
    db_session.add(me); db_session.flush()
    resource = "https://demo.example.com/mcp"
    ours = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                            resource=resource, access_ttl=3600)
    other = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                             resource="https://evil.example.com/mcp", access_ttl=3600)
    db_session.flush()

    verifier = StoaTokenVerifier(session_factory=lambda: db_session, resource_url=resource)
    ok = anyio.run(verifier.verify_token, ours.access_token)
    assert ok is not None and ok.subject == "oidc|aud"
    # Audience mismatch → rejected.
    assert anyio.run(verifier.verify_token, other.access_token) is None


def test_token_verifier_rejects_refresh_as_bearer(db_session, monkeypatch):
    # Requirement C (PINNED): a refresh token presented as a Bearer at the RS is rejected. It's a
    # live, never-expiring stoa_pat token that identity_from_bearer WOULD resolve — so without the
    # kind guard a leaked refresh token would authenticate. It must return None.
    import anyio
    from stoa.mcp.auth import StoaTokenVerifier
    from stoa.models import Identity as IdentityRow
    from stoa.oauth.tokens import issue_token_pair
    _verifier_session_scope(monkeypatch, db_session)
    me = IdentityRow(subject="oidc|ref", email="ref@x.io", is_owner=True)
    db_session.add(me); db_session.flush()
    resource = "https://demo.example.com/mcp"
    pair = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                            resource=resource, access_ttl=3600)
    db_session.flush()

    verifier = StoaTokenVerifier(session_factory=lambda: db_session, resource_url=resource)
    # The access token (right audience) still works...
    assert anyio.run(verifier.verify_token, pair.access_token) is not None
    # ...but the refresh token is NOT a bearer credential.
    assert anyio.run(verifier.verify_token, pair.refresh_token) is None


def test_provider_load_access_token_enforces_audience(db_session, monkeypatch):
    # Requirement B (PINNED, AS-active path): provider.load_access_token (the SDK's RS verifier when
    # the AS is on) rejects a token minted for another audience when expected_resource is set.
    import asyncio
    import contextlib
    from stoa.config import Settings
    from stoa.models import Identity as IdentityRow
    from stoa.oauth.consent import ConsentStash
    from stoa.oauth.provider import StoaOAuthProvider
    from stoa.oauth.tokens import issue_token_pair

    @contextlib.contextmanager
    def _scope(_factory):
        yield db_session
    monkeypatch.setattr("stoa.db.session_scope", _scope)

    me = IdentityRow(subject="oidc|paud", email="paud@x.io", is_owner=True)
    db_session.add(me); db_session.flush()
    resource = "https://demo.example.com/mcp"
    ours = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                            resource=resource, access_ttl=3600)
    other = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                             resource="https://evil.example.com/mcp", access_ttl=3600)
    db_session.flush()
    settings = Settings(oauth_as_enabled=True, auth_mode="oidc", auth_public_origin="https://demo.example.com")
    p = StoaOAuthProvider(session_factory=lambda: db_session, settings=settings,
                          stash=ConsentStash(ttl_seconds=300), expected_resource=resource)
    assert asyncio.run(p.load_access_token(ours.access_token)) is not None
    assert asyncio.run(p.load_access_token(other.access_token)) is None


def test_provider_load_access_token_pat_is_not_audience_rejected(db_session, monkeypatch):
    # The KEY "don't over-reject the PAT" assertion: the RFC 8707 audience check binds ONLY
    # an oauth_access token (minted for a specific RS). A hand-minted PAT carries NO oauth_resource
    # (it is a general credential the owner minted, valid on any of this instance's surfaces) — so even
    # with expected_resource set, the PAT MUST still resolve. It must NOT be rejected for "lacking an
    # audience". Mirrors StoaTokenVerifier ("PATs carry no audience → skip").
    import asyncio
    import contextlib
    from stoa.auth.tokens import mint_token
    from stoa.config import Settings
    from stoa.models import Identity as IdentityRow
    from stoa.oauth.consent import ConsentStash
    from stoa.oauth.provider import StoaOAuthProvider

    @contextlib.contextmanager
    def _scope(_factory):
        yield db_session
    monkeypatch.setattr("stoa.db.session_scope", _scope)

    me = IdentityRow(subject="oidc|pataud", email="pataud@x.io", is_owner=True)
    db_session.add(me); db_session.flush()
    raw, _ = mint_token(db_session, me.id, name="quick", scope="read"); db_session.flush()
    settings = Settings(oauth_as_enabled=True, auth_mode="oidc", auth_public_origin="https://demo.example.com")
    p = StoaOAuthProvider(session_factory=lambda: db_session, settings=settings,
                          stash=ConsentStash(ttl_seconds=300), expected_resource="https://demo.example.com/mcp")
    at = asyncio.run(p.load_access_token(raw))
    assert at is not None and at.subject == "oidc|pataud"
    assert at.resource is None  # not audience-bound


def test_provider_pat_widened_acceptance_does_not_widen_confinement(db_session, monkeypatch):
    # SECURITY PROOF: widening WHAT authenticates /mcp (a PAT now resolves at the AS-active RS
    # verifier) must NOT widen WHAT the PAT can DO. Once load_access_token returns an AccessToken for a
    # PAT, FastMCP stores that bearer in the auth contextvar; the tool bodies then call
    # identity_and_request_for(bearer=that PAT, allow_oauth=True) → identity_from_bearer resolves the
    # PAT → authorize_brain enforces the PAT's own scope + brain_scope. So a READ-only PAT still can't
    # write, and a brain-scoped PAT still can't reach another brain. We assert BOTH ends of that chain:
    #   (1) the PAT authenticates at load_access_token (the widened acceptance), AND
    #   (2) the PAT's confinement is intact at the identity_and_request_for + authorize_brain layer.
    import asyncio
    import contextlib
    from stoa.auth.deps import authorize_brain
    from stoa.auth.tokens import mint_token
    from stoa.config import Settings
    from stoa.mcp.auth import identity_and_request_for
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.oauth.consent import ConsentStash
    from stoa.oauth.provider import StoaOAuthProvider

    @contextlib.contextmanager
    def _scope(_factory):
        yield db_session
    monkeypatch.setattr("stoa.db.session_scope", _scope)

    me = IdentityRow(subject="oidc|conf", email="conf@x.io", is_owner=True)
    db_session.add(me); db_session.flush()
    a = Brain(name="A", owner_id=me.id); b = Brain(name="B", owner_id=me.id)
    db_session.add_all([a, b]); db_session.flush()
    # A read-only PAT scoped to brain A only.
    raw, _ = mint_token(db_session, me.id, name="ro-a", scope="read", brain_scope=a.id); db_session.flush()

    settings = Settings(oauth_as_enabled=True, auth_mode="oidc", auth_public_origin="https://demo.example.com")
    p = StoaOAuthProvider(session_factory=lambda: db_session, settings=settings,
                          stash=ConsentStash(ttl_seconds=300), expected_resource="https://demo.example.com/mcp")

    # (1) The widened acceptance: the PAT authenticates at the AS-active RS verifier.
    at = asyncio.run(p.load_access_token(raw))
    assert at is not None and at.subject == "oidc|conf"

    # (2) Confinement intact. Resolve the same PAT the way the tool bodies do (allow_oauth=True), then
    # exercise authorize_brain — the widened /mcp acceptance does NOT widen what the PAT may do.
    ident, req = identity_and_request_for(settings, db_session, bearer=raw)
    # read-only PAT → a write on its OWN brain is still blocked (scope-403).
    with pytest.raises(Exception) as write_exc:
        authorize_brain(db_session, req, ident, a.id, "write")
    assert "read-only" in str(write_exc.value)
    # brain-scoped PAT → reaching brain B (not its scope) is still a 404.
    with pytest.raises(Exception) as brain_exc:
        authorize_brain(db_session, req, ident, b.id, "read")
    assert "brain not found" in str(brain_exc.value)
