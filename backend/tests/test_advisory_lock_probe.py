"""Empirical pg17 probe for the per-brain commit advisory lock.

Per the stoa rule "empirical probes beat reasoning for DB behavior," we do NOT trust the
`pg_advisory_xact_lock`-keyed-on-brain-id design (the `_commit` serializer) until a live
pg17 confirms its four load-bearing properties. This file IS that gate. If any property
fails here, STOP and reconsider the mechanism — do not build the lock.

The four properties, proven against a real pg17 (the `pg_url`
fixture = testcontainers `pgvector/pgvector:pg17` OR `STOA_TEST_DATABASE_URL`):

  1. PRIVILEGE-FREE — the lock succeeds under a role with no relevant table privilege; it
     locks an integer key, not a row, so it needs no table/row ACL. (This is the whole reason
     we chose advisory locks over `SELECT ... FOR UPDATE`: a restricted app role may have only
     SELECT on the `brains` table, so a row-lock could demand a privilege it
     lacks.) The test role here is the container superuser, so this suite can only prove the
     WEAKER-but-sufficient form (works for the ordinary test role) + documents the Postgres
     semantics. The STRONG form — works under a RESTRICTED NON-owner role — is
     proven separately against a restricted role.
  2. SERIALIZES ON THE SAME KEY — two concurrent txns with the SAME key: the second blocks
     until the first ends. Proven deterministically with the non-blocking
     `pg_try_advisory_xact_lock` (no sleep/race, zero hang risk) AND corroborated by one real
     blocking-thread test.
  3. AUTO-RELEASED AT TRANSACTION END — on BOTH commit AND rollback (xact-scoped, no leak into
     a pooled connection): after tx1 commits, and after a separate tx rolls back, the key is
     immediately re-acquirable.
  4. DISTINCT KEYS DO NOT CONTEND — two txns on DIFFERENT keys both proceed without blocking.

Also probes the actual primitives C3 will call: `advisory_key` (deterministic UUID -> signed
`(int4, int4)`, always in range) and `brain_commit_lock`.
"""

import threading
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from stoa.ingest.locks import advisory_key, brain_commit_lock

_INT4_MIN = -(2**31)
_INT4_MAX = 2**31 - 1

_LOCK_SQL = text("SELECT pg_advisory_xact_lock(:k1, :k2)")
_TRY_SQL = text("SELECT pg_try_advisory_xact_lock(:k1, :k2)")


def _params(key: tuple[int, int]) -> dict:
    return {"k1": key[0], "k2": key[1]}


def _engine(pg_url):
    # Own engine per test (the established precedent: test_ingest_runner.py / test_mcp_e2e.py
    # open their own create_engine(pg_url)). Default pool (5) is ample for our 2-3 conns.
    return create_engine(pg_url, future=True)


def _try_lock(conn, key: tuple[int, int]) -> bool:
    """Non-blocking acquire attempt in `conn`'s (auto-begun) transaction -> True iff acquired."""
    return bool(conn.execute(_TRY_SQL, _params(key)).scalar())


# --------------------------------------------------------------------------------------------
# advisory_key: pure-function properties (no database needed)
# --------------------------------------------------------------------------------------------

def test_advisory_key_deterministic_and_in_int4_range():
    """Same UUID -> same key every time; both halves always land in the signed int4 range so
    `pg_advisory_xact_lock(int4, int4)` accepts them for ANY brain id."""
    for _ in range(2000):
        bid = uuid.uuid4()
        k1, k2 = advisory_key(bid)
        assert advisory_key(bid) == (k1, k2)          # deterministic
        assert _INT4_MIN <= k1 <= _INT4_MAX           # fits pg int4
        assert _INT4_MIN <= k2 <= _INT4_MAX


def test_advisory_key_fixed_vector_nil_uuid():
    """A stable regression anchor: the nil UUID folds to (0, 0). Guards against a silent change
    to the derivation that would desync C3's lock from a running system's held locks."""
    assert advisory_key(uuid.UUID(int=0)) == (0, 0)


def test_advisory_key_distinct_uuids_yield_distinct_keys():
    """Distinct brain ids get distinct keys (collisions only over-serialize two brains — never
    a data bug — but must be astronomically rare, so a large random batch shows zero)."""
    keys = {advisory_key(uuid.uuid4()) for _ in range(5000)}
    assert len(keys) == 5000


def test_brain_commit_lock_is_noop_on_non_postgres():
    """The C3 primitive must be inert on a non-pg bind (e.g. a sqlite unit test): no error,
    no pg-specific SQL — so non-pg paths are byte-unaffected by the lock."""
    engine = create_engine("sqlite://")
    with Session(engine) as s:
        brain_commit_lock(s, uuid.uuid4())   # must not raise, must issue no advisory-lock SQL
    engine.dispose()


# --------------------------------------------------------------------------------------------
# Property 1 — PRIVILEGE-FREE (OSS weaker-but-sufficient form)
# --------------------------------------------------------------------------------------------

def test_prop1_privilege_free_lock_needs_no_table_grant(pg_url):
    """PROPERTY 1 (weaker form). The lock is keyed on an integer, not a table row, so it needs NO
    table/row privilege. We take it under the ordinary test role while touching ZERO tables —
    it succeeds. (The test role here is the container superuser, so this is the weaker form; the
    STRONG form under a restricted non-owner role is proven separately.
    Postgres semantics: advisory locks are a
    separate lock space keyed on int8/(int4,int4), independent of any relation's ACL.)"""
    engine = _engine(pg_url)
    bid = uuid.uuid4()
    key = advisory_key(bid)
    with engine.connect() as c:
        t = c.begin()
        c.execute(_LOCK_SQL, _params(key))            # blocking form succeeds, no table touched
        assert _try_lock(c, key) is True              # re-entrant within the same backend/tx
        t.commit()
    engine.dispose()


# --------------------------------------------------------------------------------------------
# Property 2 — SERIALIZES ON THE SAME KEY
# --------------------------------------------------------------------------------------------

def test_prop2_serializes_same_key_via_try_lock(pg_url):
    """PROPERTY 2 (deterministic core). Two concurrent connections, SAME key: while A holds the
    lock in an open txn, B's non-blocking try FAILS; once A commits, B's try SUCCEEDS. No
    sleeps, no thread race — the ordering is proven by the try-lock's return value."""
    engine = _engine(pg_url)
    key = advisory_key(uuid.uuid4())
    with engine.connect() as a, engine.connect() as b:
        ta = a.begin()
        a.execute(_LOCK_SQL, _params(key))            # A acquires; txn stays open
        assert _try_lock(b, key) is False             # B is denied — A holds it (serialization)
        b.rollback()                                  # end B's probe txn
        ta.commit()                                   # A releases at commit
        assert _try_lock(b, key) is True              # now B can take it
        b.rollback()
    engine.dispose()


def test_prop2_serializes_same_key_real_blocking(pg_url):
    """PROPERTY 2 (corroborating blocking proof). A real second thread calls the BLOCKING
    `pg_advisory_xact_lock`; it must NOT return while A holds the lock, and must return promptly
    once A commits. Generous timeouts keep it non-flaky and hang-free."""
    engine = _engine(pg_url)
    key = advisory_key(uuid.uuid4())
    b_acquired = threading.Event()
    worker_error: dict[str, BaseException] = {}

    def worker():
        try:
            with engine.connect() as b:
                tb = b.begin()
                b.execute(_LOCK_SQL, _params(key))    # BLOCKS until A releases the lock
                b_acquired.set()
                tb.commit()
        except BaseException as exc:                  # noqa: BLE001 — surface any worker failure
            worker_error["exc"] = exc
            b_acquired.set()

    with engine.connect() as a:
        ta = a.begin()
        a.execute(_LOCK_SQL, _params(key))            # A holds the lock
        t = threading.Thread(target=worker)
        t.start()
        # While A holds it, B must stay blocked — the event must NOT fire within the window.
        assert not b_acquired.wait(timeout=1.5), "B acquired the lock while A still held it"
        ta.commit()                                   # release
        assert b_acquired.wait(timeout=10.0), "B never acquired the lock after A released it"
        t.join(timeout=10.0)
    assert "exc" not in worker_error, f"worker raised: {worker_error.get('exc')!r}"
    engine.dispose()


# --------------------------------------------------------------------------------------------
# Property 3 — AUTO-RELEASED AT TRANSACTION END (commit AND rollback)
# --------------------------------------------------------------------------------------------

def test_prop3_auto_released_on_commit_and_on_rollback(pg_url):
    """PROPERTY 3. The lock is transaction-scoped: it auto-releases at COMMIT and at ROLLBACK,
    so it can never leak into a pooled connection. Prove BOTH endings free the key for another
    txn."""
    engine = _engine(pg_url)
    key = advisory_key(uuid.uuid4())
    with engine.connect() as a, engine.connect() as b:
        # --- release on COMMIT ---
        ta = a.begin()
        a.execute(_LOCK_SQL, _params(key))
        assert _try_lock(b, key) is False             # held during A's txn
        b.rollback()
        ta.commit()
        assert _try_lock(b, key) is True              # freed at commit
        b.rollback()

        # --- release on ROLLBACK ---
        ta2 = a.begin()
        a.execute(_LOCK_SQL, _params(key))
        assert _try_lock(b, key) is False             # held again during A's second txn
        b.rollback()
        ta2.rollback()                                # A rolls back
        assert _try_lock(b, key) is True              # freed at rollback too
        b.rollback()
    engine.dispose()


# --------------------------------------------------------------------------------------------
# Property 4 — DISTINCT KEYS DO NOT CONTEND
# --------------------------------------------------------------------------------------------

def test_prop4_distinct_keys_do_not_contend(pg_url):
    """PROPERTY 4. Two different brains (different keys) never block each other: while A holds
    key_a, B immediately acquires key_b."""
    engine = _engine(pg_url)
    key_a = advisory_key(uuid.uuid4())
    key_b = advisory_key(uuid.uuid4())
    assert key_a != key_b
    with engine.connect() as a, engine.connect() as b:
        ta = a.begin()
        a.execute(_LOCK_SQL, _params(key_a))          # A holds key_a
        assert _try_lock(b, key_b) is True            # B gets a DIFFERENT key with no contention
        b.rollback()
        ta.commit()
    engine.dispose()


# --------------------------------------------------------------------------------------------
# The actual C3 primitive — brain_commit_lock — serializes end to end
# --------------------------------------------------------------------------------------------

def test_brain_commit_lock_helper_serializes_on_same_brain(pg_url):
    """Prove the exact helper C3 calls (`brain_commit_lock(session, brain_id)`) serializes:
    while a Session holds the brain's commit lock in an open txn, a second connection's try on
    the SAME derived key is denied; after the Session's txn ends, the key is free."""
    engine = _engine(pg_url)
    brain_id = uuid.uuid4()
    key = advisory_key(brain_id)
    with Session(engine) as s, engine.connect() as b:
        s.begin()
        brain_commit_lock(s, brain_id)                # the real primitive takes the xact lock
        assert _try_lock(b, key) is False             # a concurrent commit into the SAME brain waits
        b.rollback()
        s.commit()                                    # end the "commit" txn -> release
        assert _try_lock(b, key) is True
        b.rollback()
    engine.dispose()
