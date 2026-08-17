from datetime import datetime, timezone

import pytest
from sqlalchemy.exc import IntegrityError


def test_oauth_client_persists(db_session):
    from stoa.models import OAuthClient
    c = OAuthClient(client_id="cid-1", client_secret_hash="h", redirect_uris=["https://a/cb"],
                    token_endpoint_auth_method="client_secret_post",
                    grant_types=["authorization_code", "refresh_token"], response_types=["code"],
                    client_name="ChatGPT")
    db_session.add(c); db_session.flush()
    got = db_session.get(OAuthClient, "cid-1")
    assert got.client_name == "ChatGPT" and got.redirect_uris == ["https://a/cb"]
    assert got.owner_id is None and got.disabled_at is None


def test_oauth_auth_code_persists(db_session):
    from stoa.models import OAuthAuthorizationCode
    code = OAuthAuthorizationCode(
        code_hash="ch", client_id="cid-1", owner_id=None, redirect_uri="https://a/cb",
        scope="read", resource="https://demo/mcp", code_challenge="cc",
        code_challenge_method="S256", expires_at=datetime.now(timezone.utc))
    # a client row must exist for the FK
    from stoa.models import OAuthClient
    db_session.add(OAuthClient(client_id="cid-1", redirect_uris=["https://a/cb"])); db_session.flush()
    db_session.add(code); db_session.flush()
    assert db_session.get(OAuthAuthorizationCode, "ch").consumed_at is None


def test_oauth_auth_code_rejects_unknown_client_fk(db_session):
    """The client_id FK to oauth_clients is live: a code for a non-existent client must fail."""
    from stoa.models import OAuthAuthorizationCode
    db_session.add(OAuthAuthorizationCode(
        code_hash="orphan", client_id="no-such-client", owner_id=None, redirect_uri="https://a/cb",
        scope="read", code_challenge="cc", code_challenge_method="S256",
        expires_at=datetime.now(timezone.utc)))
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_oauth_consent_unique_per_owner_client(db_session):
    """uq_consent_owner_client: the first (owner, client) consent persists (revoked_at NULL);
    a SECOND consent for the same pair must be rejected by the unique constraint."""
    from stoa.models import Identity as IdentityRow, OAuthClient, OAuthConsent
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); db_session.add(me)
    db_session.add(OAuthClient(client_id="cid-1", redirect_uris=["https://a/cb"])); db_session.flush()
    db_session.add(OAuthConsent(owner_id=me.id, client_id="cid-1", scope="read")); db_session.flush()
    got = db_session.query(OAuthConsent).filter_by(owner_id=me.id, client_id="cid-1").one()
    assert got.revoked_at is None
    # A duplicate (owner, client) pair violates uq_consent_owner_client.
    db_session.add(OAuthConsent(owner_id=me.id, client_id="cid-1", scope="write"))
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_apitoken_oauth_columns_default_pat(db_session):
    from stoa.models import Identity as IdentityRow, ApiToken
    me = IdentityRow(subject="oidc|me2", email="m2@x.io"); db_session.add(me); db_session.flush()
    t = ApiToken(identity_id=me.id, token_hash="th", last4="abcd", name="x", scope="read")
    db_session.add(t); db_session.flush()
    assert t.kind == "pat" and t.client_id is None and t.oauth_resource is None and t.refresh_parent_id is None
