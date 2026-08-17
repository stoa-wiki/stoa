"""Refresh-token reuse detection (RFC 6819 §5.2.2.3) — the provider-layer family kill (red-team).

CRITICAL FLOW FACT this suite pins: the SDK's token handler calls provider.load_refresh_token FIRST;
if it returns None the SDK raises invalid_grant and NEVER calls exchange/rotate. load_refresh returns
None for a REVOKED token, so a REPLAYED (already-rotated-out) refresh never reaches
rotate_refresh_token. Therefore revoke-family-on-replay MUST live in load_refresh_token — when a
presented refresh is found-but-revoked for this client — not only in rotate. These tests drive the
provider exactly as the SDK does.

Async-test + session harness mirror test_oauth_provider.py: sync functions drive each `await` via
asyncio.run(...), and stoa.db.session_scope is monkeypatched to yield the shared db_session without
committing/closing, so the provider's real logic runs against a live Postgres row set.
"""

from __future__ import annotations

import asyncio
import contextlib

import pytest


@pytest.fixture(autouse=True)
def _no_commit_session_scope(monkeypatch, db_session):
    @contextlib.contextmanager
    def _scope(_factory):
        yield db_session

    monkeypatch.setattr("stoa.db.session_scope", _scope)


def _provider(db_session):
    from stoa.config import Settings
    from stoa.oauth.consent import ConsentStash
    from stoa.oauth.provider import StoaOAuthProvider

    settings = Settings(oauth_as_enabled=True, auth_mode="oidc", auth_public_origin="https://demo")
    return StoaOAuthProvider(session_factory=lambda: db_session, settings=settings,
                             stash=ConsentStash(ttl_seconds=600))


def _seed(db_session):
    from stoa.models import Identity as IdentityRow, OAuthClient
    me = IdentityRow(subject="oidc|reuse", email="reuse@x.io", is_owner=True); db_session.add(me)
    db_session.add(OAuthClient(client_id="cid", redirect_uris=["https://a/cb"])); db_session.flush()
    return me


def test_replay_of_revoked_refresh_kills_whole_family_and_audits(db_session):
    # The core RFC 6819 §5.2.2.3 scenario. issue → rotate (old refresh now revoked, new pair live) →
    # present the OLD (revoked) refresh again via provider.load_refresh_token → returns None AND the
    # NEW (still-valid) refresh in the family is now revoked too (the whole lineage is dead). This is
    # the attacker-stole-an-old-refresh defense: replaying it can't keep the family alive.
    from stoa.auth.audit import list_auth_events
    from stoa.oauth.tokens import issue_token_pair, load_refresh, rotate_refresh_token

    me = _seed(db_session)
    first = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                             resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    second = rotate_refresh_token(db_session, raw_refresh=first.refresh_token, client_id="cid",
                                  scope="read", resource="https://demo/mcp", access_ttl=3600)
    db_session.flush()
    # Sanity: after the legit rotation the NEW refresh is live, the OLD one is revoked.
    assert load_refresh(db_session, second.refresh_token, client_id="cid") is not None
    assert load_refresh(db_session, first.refresh_token, client_id="cid") is None

    p = _provider(db_session)
    client = asyncio.run(p.get_client("cid"))
    # Replay the OLD (revoked) refresh through the SDK entry point.
    assert asyncio.run(p.load_refresh_token(client, first.refresh_token)) is None
    db_session.flush()
    # The replay triggered a FAMILY kill: the still-valid rotated refresh is now dead too.
    assert load_refresh(db_session, second.refresh_token, client_id="cid") is None
    # ...and an audit row was written.
    events = [e.event for e in list_auth_events(db_session, actor_id=me.id)]
    assert "oauth.refresh.reuse_detected" in events


def test_legit_single_rotation_does_not_trigger_family_revoke(db_session):
    # No false positive: a normal rotate → the new refresh still loads fine (no family kill fired).
    from stoa.auth.audit import list_auth_events
    from stoa.oauth.tokens import issue_token_pair, load_refresh, rotate_refresh_token

    me = _seed(db_session)
    first = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                             resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    second = rotate_refresh_token(db_session, raw_refresh=first.refresh_token, client_id="cid",
                                  scope="read", resource="https://demo/mcp", access_ttl=3600)
    db_session.flush()
    # The NEW refresh loads through the provider (a legit continued session), and stays live.
    p = _provider(db_session)
    client = asyncio.run(p.get_client("cid"))
    rt = asyncio.run(p.load_refresh_token(client, second.refresh_token))
    assert rt is not None and rt.subject == str(me.id)
    db_session.flush()
    assert load_refresh(db_session, second.refresh_token, client_id="cid") is not None
    # No reuse event recorded for a clean rotation.
    events = [e.event for e in list_auth_events(db_session, actor_id=me.id)]
    assert "oauth.refresh.reuse_detected" not in events


def test_unknown_refresh_returns_none_without_family_action(db_session):
    # A garbage/unknown token must return None with NO family action and NO audit event — the
    # reuse-detection lookup (find_revoked_refresh) returns None for a token with no row, so we don't
    # revoke anything (and can't leak that some other family exists).
    from stoa.auth.audit import list_auth_events
    from stoa.oauth.tokens import issue_token_pair, load_refresh

    me = _seed(db_session)
    # An unrelated live family that must survive an unknown-token probe.
    live = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                            resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    p = _provider(db_session)
    client = asyncio.run(p.get_client("cid"))
    assert asyncio.run(p.load_refresh_token(client, "stoa_pat_totally-unknown")) is None
    db_session.flush()
    # The unrelated live family is untouched.
    assert load_refresh(db_session, live.refresh_token, client_id="cid") is not None
    assert list_auth_events(db_session, actor_id=me.id) == []


def test_revoked_refresh_of_other_client_is_not_a_replay_here(db_session):
    # Client-binding on reuse detection: a revoked refresh minted for client A, presented under
    # client B, is NOT B's replay — find_revoked_refresh filters on client_id, so B's call returns
    # None with no family action against A's family. (Prevents one client poking another's lineage.)
    from stoa.auth.audit import list_auth_events
    from stoa.models import OAuthClient
    from stoa.oauth.tokens import issue_token_pair, load_refresh, revoke_by_raw

    me = _seed(db_session)
    db_session.add(OAuthClient(client_id="other", redirect_uris=["https://b/cb"])); db_session.flush()
    a = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                         resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    # Revoke A's refresh directly (simulating it having been rotated out / revoked).
    revoke_by_raw(db_session, a.refresh_token); db_session.flush()

    p = _provider(db_session)
    other = asyncio.run(p.get_client("other"))
    # Present A's revoked refresh under client 'other' → None, and NO family action (client mismatch).
    assert asyncio.run(p.load_refresh_token(other, a.refresh_token)) is None
    db_session.flush()
    events = [e.event for e in list_auth_events(db_session, actor_id=me.id)]
    assert "oauth.refresh.reuse_detected" not in events
