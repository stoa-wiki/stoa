def test_stash_roundtrip_and_single_pop():
    from stoa.oauth.consent import PendingAuth, ConsentStash
    stash = ConsentStash(ttl_seconds=600)
    pa = PendingAuth(client_id="cid", redirect_uri="https://a/cb", scope="read",
                     resource="https://demo/mcp", code_challenge="cc", state="xyz",
                     client_name="ChatGPT")
    rid = stash.put(pa)
    assert isinstance(rid, str) and len(rid) >= 16
    got = stash.get(rid)
    assert got is not None and got.client_id == "cid" and got.state == "xyz"
    # pop removes it (single-use on approval).
    popped = stash.pop(rid)
    assert popped is not None and stash.get(rid) is None


def test_pop_is_single_winner():
    """pop() is the atomic single-winner gate (Fix #1): a SECOND pop of the same rid returns None
    even with NO intervening get() — so two concurrent approve POSTs can never both mint a code."""
    from stoa.oauth.consent import PendingAuth, ConsentStash
    stash = ConsentStash(ttl_seconds=600)
    rid = stash.put(PendingAuth(client_id="cid", redirect_uri="https://a/cb", scope="read",
                                resource=None, code_challenge="cc", state="s", client_name="x"))
    first = stash.pop(rid)
    second = stash.pop(rid)   # no get() between the pops
    assert first is not None and first.client_id == "cid"
    assert second is None, "a second pop of the same rid must return None (single-winner)"


def test_stash_expiry():
    from stoa.oauth.consent import ConsentStash, PendingAuth
    stash = ConsentStash(ttl_seconds=0)
    rid = stash.put(PendingAuth(client_id="cid", redirect_uri="https://a/cb", scope="read",
                                resource=None, code_challenge="cc", state=None, client_name="x"))
    # ttl=0 -> immediately expired.
    assert stash.get(rid) is None


def test_get_unknown_rid_returns_none():
    from stoa.oauth.consent import ConsentStash
    stash = ConsentStash(ttl_seconds=600)
    assert stash.get("nonexistent") is None
    assert stash.pop("nonexistent") is None


def _pa(cid="cid"):
    from stoa.oauth.consent import PendingAuth
    return PendingAuth(client_id=cid, redirect_uri="https://a/cb", scope="read",
                       resource=None, code_challenge="cc", state=None, client_name="x")


def test_put_enforces_hard_cap_evicting_oldest(monkeypatch):
    # L9: an unauth (rate-limited, slow) attacker must not grow _items forever. put() enforces a hard
    # cap by evicting the OLDEST entries once over it. Shrink the cap to a tiny value so the test is
    # fast, then overflow it — len stays <= cap and the MOST-RECENT put is still retrievable.
    import stoa.oauth.consent as consent
    monkeypatch.setattr(consent, "_MAX_ENTRIES", 8, raising=True)
    stash = consent.ConsentStash(ttl_seconds=600)
    rids = [stash.put(_pa()) for _ in range(20)]  # 20 >> cap of 8
    assert len(stash._items) <= 8, "put must bound the stash to the cap"
    # The most-recent put survives (newest kept, oldest evicted).
    assert stash.get(rids[-1]) is not None
    # The very first (oldest) put was evicted.
    assert stash.get(rids[0]) is None


def test_put_sweeps_expired_entries():
    # L9: put() opportunistically sweeps EXPIRED entries so they can't accumulate even below the cap.
    # ttl=0 → every prior entry is immediately expired; the next put rebuilds without them, leaving
    # only the just-put live entry. (Mirrors the existing ttl=0 expiry test pattern.)
    from stoa.oauth.consent import ConsentStash
    stash = ConsentStash(ttl_seconds=0)
    stash.put(_pa()); stash.put(_pa()); stash.put(_pa())
    # Each of the earlier three is already expired; a subsequent put sweeps them.
    live_rid = stash.put(_pa())
    assert len(stash._items) <= 1, "expired entries must be swept on put"
    # ttl=0 also makes the just-put entry read as expired via get(), but it survived the sweep write.
    assert live_rid in stash._items
