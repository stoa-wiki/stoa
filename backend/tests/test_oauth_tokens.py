import uuid


def _owner(db_session):
    from stoa.models import Identity as IdentityRow
    me = IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True)
    db_session.add(me); db_session.flush()
    return me


def _client(db_session):
    from stoa.models import OAuthClient
    c = OAuthClient(client_id="cid", redirect_uris=["https://a/cb"]); db_session.add(c); db_session.flush()
    return c


def test_issue_pair_returns_raw_and_persists_hashes(db_session):
    from stoa.oauth.tokens import issue_token_pair
    from stoa.auth.tokens import identity_from_bearer
    me = _owner(db_session); _client(db_session)
    pair = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                            resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    # allow_oauth=True: an oauth_access token is valid only on the OAuth/MCP surface (the /api default
    # is PAT-only). This proves the minted access token resolves to the owner on that surface.
    ident = identity_from_bearer(db_session, pair.access_token, allow_oauth=True)
    assert ident is not None and ident.subject == "oidc|owner" and ident.source == "token"
    assert pair.refresh_token and pair.access_token != pair.refresh_token
    assert pair.expires_in == 3600 and pair.scope == "read"


def test_rotate_revokes_old_refresh_and_issues_new(db_session):
    from stoa.oauth.tokens import issue_token_pair, rotate_refresh_token, load_refresh
    from stoa.auth.tokens import identity_from_bearer
    me = _owner(db_session); _client(db_session)
    first = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                             resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    second = rotate_refresh_token(db_session, raw_refresh=first.refresh_token,
                                  client_id="cid", scope="read", resource="https://demo/mcp",
                                  access_ttl=3600); db_session.flush()
    assert load_refresh(db_session, first.refresh_token, client_id="cid") is None
    assert load_refresh(db_session, second.refresh_token, client_id="cid") is not None
    # The rotated access token resolves on the OAuth/MCP surface (allow_oauth=True), not /api.
    assert identity_from_bearer(db_session, second.access_token, allow_oauth=True).subject == "oidc|owner"


def test_rotate_unknown_refresh_raises(db_session):
    from stoa.oauth.tokens import rotate_refresh_token
    _client(db_session)
    import pytest
    with pytest.raises(ValueError):
        rotate_refresh_token(db_session, raw_refresh="stoa_pat_nope", client_id="cid",
                             scope="read", resource="https://demo/mcp", access_ttl=3600)


def test_issue_stamps_family_id_on_both_access_and_refresh(db_session):
    # Red-team (RFC 6819 §5.2.2.3): a fresh grant opens ONE family; the access + refresh rows
    # both carry it, so the lineage is revocable in a single UPDATE.
    from stoa.oauth.tokens import issue_token_pair
    from stoa.auth.tokens import hash_token
    from stoa.models import ApiToken
    me = _owner(db_session); _client(db_session)
    pair = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                            resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    acc = db_session.execute(
        __import__("sqlalchemy").select(ApiToken).where(
            ApiToken.token_hash == hash_token(pair.access_token))).scalars().one()
    ref = db_session.execute(
        __import__("sqlalchemy").select(ApiToken).where(
            ApiToken.token_hash == hash_token(pair.refresh_token))).scalars().one()
    assert acc.family_id is not None and ref.family_id is not None
    assert acc.family_id == ref.family_id  # both in the SAME family
    assert acc.kind == "oauth_access" and ref.kind == "oauth_refresh"


def test_family_id_inherited_across_rotation(db_session):
    # A rotated pair INHERITS the original family — the whole lineage stays one revocable unit.
    from sqlalchemy import select
    from stoa.oauth.tokens import issue_token_pair, rotate_refresh_token
    from stoa.auth.tokens import hash_token
    from stoa.models import ApiToken
    me = _owner(db_session); _client(db_session)
    first = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                             resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    orig_family = db_session.execute(select(ApiToken).where(
        ApiToken.token_hash == hash_token(first.refresh_token))).scalars().one().family_id
    second = rotate_refresh_token(db_session, raw_refresh=first.refresh_token, client_id="cid",
                                  scope="read", resource="https://demo/mcp", access_ttl=3600)
    db_session.flush()
    new_family = db_session.execute(select(ApiToken).where(
        ApiToken.token_hash == hash_token(second.refresh_token))).scalars().one().family_id
    assert new_family is not None and new_family == orig_family


def test_revoke_family_kills_all_live_tokens_idempotently(db_session):
    # revoke_family revokes every not-yet-revoked token in a family; a second call is a no-op.
    from sqlalchemy import select
    from stoa.oauth.tokens import issue_token_pair, rotate_refresh_token, revoke_family, load_refresh
    from stoa.auth.tokens import hash_token
    from stoa.models import ApiToken
    me = _owner(db_session); _client(db_session)
    first = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                             resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    family = db_session.execute(select(ApiToken).where(
        ApiToken.token_hash == hash_token(first.refresh_token))).scalars().one().family_id
    second = rotate_refresh_token(db_session, raw_refresh=first.refresh_token, client_id="cid",
                                  scope="read", resource="https://demo/mcp", access_ttl=3600)
    db_session.flush()
    # The new refresh is live before the family revoke...
    assert load_refresh(db_session, second.refresh_token, client_id="cid") is not None
    revoke_family(db_session, family); db_session.flush()
    # ...and dead after — the whole lineage is revoked.
    assert load_refresh(db_session, second.refresh_token, client_id="cid") is None
    live = db_session.execute(select(ApiToken).where(
        ApiToken.family_id == family, ApiToken.revoked_at.is_(None))).scalars().all()
    assert live == []
    # Idempotent: a second call over an all-revoked family is a harmless no-op (no error).
    revoke_family(db_session, family); db_session.flush()
    revoke_family(db_session, None)  # None guard → no-op, never a table-wide UPDATE


def test_rotate_replay_through_atomic_path_raises_invalid_grant(db_session):
    # TOCTOU / replay contract (RFC 6819 §5.2.2.3): after one legit rotation the SAME old raw refresh
    # can't rotate again — it raises invalid_grant. Note the PATH: rotate_refresh_token calls
    # load_refresh first, which returns None for the now-revoked old token, so a sequential replay
    # exits at `old is None` (NOT the `won is None` family-kill branch). That's by design: per the
    # CRITICAL FLOW FACT the SDK never routes a replayed/revoked refresh to rotate at all — it calls
    # provider.load_refresh_token first, and THAT is where the family kill fires (see
    # test_oauth_refresh_reuse.py). rotate's `won is None` family-kill defends only the narrow window
    # where TWO rotations both pass load_refresh and race the atomic UPDATE (test below). So this test
    # asserts ONLY the deterministic invalid_grant the SDK depends on — not a family kill.
    import pytest
    from stoa.oauth.tokens import issue_token_pair, rotate_refresh_token
    me = _owner(db_session); _client(db_session)
    first = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                             resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    rotate_refresh_token(db_session, raw_refresh=first.refresh_token, client_id="cid",
                         scope="read", resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    # Re-presenting the OLD (now revoked) refresh to rotate must raise invalid_grant.
    with pytest.raises(ValueError):
        rotate_refresh_token(db_session, raw_refresh=first.refresh_token, client_id="cid",
                             scope="read", resource="https://demo/mcp", access_ttl=3600)


def test_rotate_concurrent_race_single_issuer(pg_url):
    """TOCTOU proof (red-team): two independent Sessions concurrently rotate the SAME refresh;
    EXACTLY ONE issues a new pair, the other raises invalid_grant. Proves rotation's revoke is an
    atomic compare-and-swap (conditional UPDATE + RETURNING), NOT a read-then-write that could let
    both concurrent rotations issue (a read-then-write would give ["issued","issued"] → two live pairs
    from one grant). Threaded race with a Barrier, each thread its own Session + commit (mirrors the
    M1 store race test); looped so a single lucky schedule can't hide a regression.

    We assert the ROBUST invariant only: one-issues-one-fails, and NEVER a double-issue leak (at most
    the single winner's fresh pair survives — a non-atomic rotate would leave 4 live tokens). We do
    NOT assert the family is fully dead here: the loser is non-deterministic between two correct paths
    — if its load_refresh runs before the winner commits it hits `won is None` and kills the family;
    if after, it sees the token already revoked and exits at `old is None` (no kill, leaving the
    winner's fresh pair alive). Deterministic family-kill-on-replay is proven at the provider layer in
    test_oauth_refresh_reuse.py, which is where the real SDK flow routes a replay."""
    import threading

    from sqlalchemy import create_engine, select, text
    from sqlalchemy.orm import Session

    from stoa.models import Base, Identity as IdentityRow, OAuthClient, ApiToken
    from stoa.oauth.tokens import issue_token_pair, rotate_refresh_token

    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    try:
        for _round in range(4):
            with Session(engine) as s:
                s.query(ApiToken).delete()
                me = s.execute(select(IdentityRow).where(
                    IdentityRow.subject == "oidc|race")).scalars().first()
                if me is None:
                    me = IdentityRow(subject="oidc|race", email="race@x.io", is_owner=True); s.add(me)
                if s.get(OAuthClient, "cid") is None:
                    s.add(OAuthClient(client_id="cid", redirect_uris=["https://a/cb"]))
                s.flush()
                pair = issue_token_pair(s, owner_id=me.id, client_id="cid", scope="read",
                                        resource="https://demo/mcp", access_ttl=3600)
                family = s.execute(select(ApiToken).where(
                    ApiToken.kind == "oauth_refresh")).scalars().one().family_id
                s.commit()

            barrier = threading.Barrier(2)
            outcomes: list[str] = []
            lock = threading.Lock()

            def worker():
                with Session(engine) as ws:
                    barrier.wait()
                    try:
                        rotate_refresh_token(ws, raw_refresh=pair.refresh_token, client_id="cid",
                                             scope="read", resource="https://demo/mcp", access_ttl=3600)
                        ws.commit()
                        res = "issued"
                    except ValueError:
                        ws.commit()  # commit the family-revoke side-effect of the rowcount-0 branch
                        res = "invalid_grant"
                    except Exception as exc:  # surface an unexpected failure loudly
                        ws.rollback()
                        res = f"error:{type(exc).__name__}"
                    with lock:
                        outcomes.append(res)

            threads = [threading.Thread(target=worker) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=15)

            assert sorted(outcomes) == ["invalid_grant", "issued"], f"expected one of each, got {outcomes}"
            # No double-issue leak: at most the single winner's fresh pair (refresh+access) survives.
            # A non-atomic rotate would let BOTH issue → 4 live tokens in the family.
            with Session(engine) as s:
                live = s.execute(select(ApiToken).where(
                    ApiToken.family_id == family, ApiToken.revoked_at.is_(None))).scalars().all()
                assert len(live) <= 2, f"double-issue leak: {len(live)} live tokens in one family"
    finally:
        engine.dispose()


def test_load_refresh_wrong_client_returns_none(db_session):
    from stoa.oauth.tokens import issue_token_pair, load_refresh
    from stoa.models import OAuthClient
    me = _owner(db_session); _client(db_session)
    db_session.add(OAuthClient(client_id="other", redirect_uris=["https://b/cb"])); db_session.flush()
    pair = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                            resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    # A refresh token minted for 'cid' must not load under 'other' (client-binding).
    assert load_refresh(db_session, pair.refresh_token, client_id="other") is None


def test_revoke_cascades_access_and_refresh(db_session):
    from stoa.oauth.tokens import issue_token_pair, revoke_by_raw, load_refresh
    from stoa.auth.tokens import identity_from_bearer
    me = _owner(db_session); _client(db_session)
    pair = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                            resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    # Revoking the ACCESS token also revokes its parent refresh (cascade both directions).
    revoke_by_raw(db_session, pair.access_token); db_session.flush()
    # allow_oauth=True so this assertion depends on the REVOKE, not the kind gate: a NON-revoked
    # oauth_access token WOULD resolve on the MCP surface, so None here genuinely proves the cascade
    # (with the default allow_oauth=False it would return None regardless — a tautology, GH re-arm).
    assert identity_from_bearer(db_session, pair.access_token, allow_oauth=True) is None
    assert load_refresh(db_session, pair.refresh_token, client_id="cid") is None


def test_revoke_refresh_cascades_to_access(db_session):
    from stoa.oauth.tokens import issue_token_pair, revoke_by_raw
    from stoa.auth.tokens import identity_from_bearer
    me = _owner(db_session); _client(db_session)
    pair = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                            resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    revoke_by_raw(db_session, pair.refresh_token); db_session.flush()
    # allow_oauth=True: depend on the cascade, not the kind gate (see the sibling test) — a
    # non-revoked oauth_access would resolve on the MCP surface, so None proves the refresh→access cascade.
    assert identity_from_bearer(db_session, pair.access_token, allow_oauth=True) is None


def test_revoke_by_raw_oauth_kills_whole_family_across_generations(db_session):
    # L6: revoking ANY oauth token kills its ENTIRE family (RFC 7009 SHOULD), not just its direct
    # access<->refresh pair. Rotate once so the family spans TWO generations (2 refreshes + 2 accesses),
    # then revoke ONE access token from the FIRST generation → EVERY token in the family must be dead,
    # INCLUDING the still-live 2nd generation. The old impl only cascaded the direct pair (the gen1
    # access + its gen1 refresh parent, both already revoked by the rotation), so the live gen2 sibling
    # tokens would SURVIVE the revoke → this fails first on the old impl.
    from stoa.oauth.tokens import issue_token_pair, rotate_refresh_token, revoke_by_raw, load_refresh
    from stoa.auth.tokens import identity_from_bearer
    me = _owner(db_session); _client(db_session)
    first = issue_token_pair(db_session, owner_id=me.id, client_id="cid", scope="read",
                             resource="https://demo/mcp", access_ttl=3600); db_session.flush()
    second = rotate_refresh_token(db_session, raw_refresh=first.refresh_token, client_id="cid",
                                  scope="read", resource="https://demo/mcp", access_ttl=3600)
    db_session.flush()
    # The 2nd generation is live before the revoke (the 1st was rotated out already).
    assert load_refresh(db_session, second.refresh_token, client_id="cid") is not None
    assert identity_from_bearer(db_session, second.access_token, allow_oauth=True) is not None
    # Revoke the FIRST generation's access token → the whole lineage, both generations, must die.
    # (Old impl re-touches only gen1's already-dead pair and leaves the live gen2 sibling alive.)
    revoke_by_raw(db_session, first.access_token); db_session.flush()
    assert load_refresh(db_session, first.refresh_token, client_id="cid") is None
    assert load_refresh(db_session, second.refresh_token, client_id="cid") is None
    assert identity_from_bearer(db_session, first.access_token, allow_oauth=True) is None
    assert identity_from_bearer(db_session, second.access_token, allow_oauth=True) is None


def test_revoke_by_raw_pat_revokes_only_its_single_row(db_session):
    # L6 regression: a PAT (kind "pat", family_id None) has NO family — revoke_by_raw must revoke ONLY
    # its single row and never touch an unrelated token (no accidental table-wide / cross-token revoke).
    from stoa.oauth.tokens import revoke_by_raw
    from stoa.auth.tokens import mint_token, identity_from_bearer
    me = _owner(db_session)
    raw_a, _ = mint_token(db_session, me.id, name="a", scope="read")
    raw_b, _ = mint_token(db_session, me.id, name="b", scope="read"); db_session.flush()
    revoke_by_raw(db_session, raw_a); db_session.flush()
    assert identity_from_bearer(db_session, raw_a) is None       # the revoked PAT is dead
    assert identity_from_bearer(db_session, raw_b) is not None   # the sibling PAT is untouched
