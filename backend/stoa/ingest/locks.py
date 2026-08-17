"""Per-brain commit serialization via Postgres transaction-scoped advisory locks.

Why this primitive exists
-------------------------
Two ingest jobs committing into ONE brain at the same time can each resolve their new
entities against a brain state that does NOT yet contain the other's in-flight writes ->
duplicate nodes/edges. The fix is to take a per-brain lock at the top of the
graph-write transaction (`_commit`) so concurrent commits into the SAME brain serialize:
the second commit blocks until the first COMMITs, then re-resolves against the now-committed
state. Different brains never contend.

Why `pg_advisory_xact_lock` (and not `SELECT ... FOR UPDATE` on the brains row)
------------------------------------------------------------------------------
The lock is on an integer KEY, not a table row, so it needs NO table privilege. This is
load-bearing when a restricted DB role is in play: a `stoa_app` role with SELECT-only on the
`brains` table means a `SELECT ... FOR UPDATE` row-lock could demand a privilege it
lacks, whereas the advisory lock cannot. The lock is transaction-scoped (`_xact_`), so it
auto-releases at COMMIT *and* ROLLBACK -- no leak into a pooled connection. Every property
this design relies on is proven empirically against a live pg17 in
`tests/test_advisory_lock_probe.py` (the C0 gate).

The key derivation (why two int4 halves)
-----------------------------------------
`pg_advisory_xact_lock` has two forms: a single `bigint`, or a pair `(int4, int4)`. A brain
id is a UUID (128 bits) -- too wide for one signed bigint (63 usable bits). So we fold the
full 128-bit UUID into 64 bits (XOR the high and low 64-bit halves, using ALL the entropy)
and split that into two signed int4 halves. A hypothetical fold collision between two
distinct brain ids would only cause two DIFFERENT brains to serialize on one lock -- a
correctness-safe over-serialization (marginally less concurrency), never a data bug -- and
for random UUIDv4 it is astronomically unlikely.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

_INT4_MIN = -(2**31)
_INT4_MAX = 2**31 - 1
_U32_MASK = 0xFFFFFFFF
_U64_MASK = 0xFFFFFFFFFFFFFFFF


def _to_signed_int32(x: int) -> int:
    """Map an unsigned 32-bit value into the signed int4 range [-2**31, 2**31-1]."""
    x &= _U32_MASK
    return x - 2**32 if x >= 2**31 else x


def advisory_key(brain_id: uuid.UUID) -> tuple[int, int]:
    """Deterministically derive a stable ``(int4, int4)`` advisory-lock key from a brain UUID.

    Folds all 128 bits of the UUID into 64 bits, then splits into two signed int4 halves so
    the pair is accepted by ``pg_advisory_xact_lock(int4, int4)``. Pure + deterministic: the
    same UUID always yields the same key, so C3's `_commit` lock and this probe agree.
    """
    n = brain_id.int  # 128-bit unsigned
    folded = ((n >> 64) ^ (n & _U64_MASK)) & _U64_MASK
    hi = (folded >> 32) & _U32_MASK
    lo = folded & _U32_MASK
    return _to_signed_int32(hi), _to_signed_int32(lo)


def brain_commit_lock(session: Session, brain_id: uuid.UUID) -> None:
    """Take the per-brain commit lock (transaction-scoped) inside ``session``'s transaction.

    Concurrent callers with the SAME ``brain_id`` serialize: the second blocks here until the
    first transaction ends (COMMIT or ROLLBACK). This is the primitive C3 calls at the top of
    the graph-write ``_commit``. The lock auto-releases when ``session``'s transaction ends.

    No-op on non-PostgreSQL binds (e.g. a sqlite unit test) so those paths are unaffected.
    """
    bind = session.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return
    k1, k2 = advisory_key(brain_id)
    session.execute(text("SELECT pg_advisory_xact_lock(:k1, :k2)"), {"k1": k1, "k2": k2})
