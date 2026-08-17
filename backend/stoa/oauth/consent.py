from __future__ import annotations

import secrets
import time
from dataclasses import dataclass

# Hard cap on in-flight pending authorizations. A real instance has a handful at any moment, so this
# is generous; it exists so an unauth caller (rate-limited, so slow) can't grow the stash without
# bound via /authorize requests that are never approved. Over the cap after a sweep → evict oldest.
_MAX_ENTRIES = 1024


@dataclass
class PendingAuth:
    client_id: str
    redirect_uri: str
    scope: str
    resource: str | None
    code_challenge: str
    state: str | None
    client_name: str


class ConsentStash:
    """In-process, TTL'd store of pending authorization requests keyed by an opaque rid. Single-instance
    (matches SessionStore); the interface is the seam for a shared store in a multi-instance deployment. NOT the
    security boundary — the rid only names a server-side record; the logged-in session is what authorizes."""

    def __init__(self, ttl_seconds: int) -> None:
        self._ttl = ttl_seconds
        self._items: dict[str, tuple[float, PendingAuth]] = {}

    def put(self, pa: PendingAuth) -> str:
        # Bound the stash so an unauth (rate-limited, slow) caller can't grow _items forever with
        # never-approved /authorize requests. Opportunistically (a) sweep expired entries, then (b)
        # if still over the hard cap, evict the OLDEST (by stored timestamp) down to the cap. The
        # get/pop single-winner semantics are untouched — this only trims dead/overflow entries.
        # Thread-safety: single-worker today (matches SessionStore), and both steps are dict-
        # comprehension rebuilds / a bounded pop loop that are safe under the GIL for the sync-
        # threadpool handler. If this ever runs multi-worker, guard with a threading.Lock as
        # ratelimit.py's TokenBucket does.
        now = time.time()
        self._items = {k: v for k, v in self._items.items() if now - v[0] < self._ttl}
        cap = _MAX_ENTRIES
        if len(self._items) >= cap:
            # Evict oldest-first until we're strictly below the cap (leaving room for the new entry).
            for old_rid in sorted(self._items, key=lambda k: self._items[k][0])[:len(self._items) - cap + 1]:
                self._items.pop(old_rid, None)
        rid = secrets.token_urlsafe(24)
        self._items[rid] = (now, pa)
        return rid

    def get(self, rid: str) -> PendingAuth | None:
        item = self._items.get(rid)
        if item is None:
            return None
        ts, pa = item
        # `>=` (not `>`): an entry at exactly its TTL boundary is expired. This also makes ttl=0
        # deterministically expire even when put() and this read land in the same clock tick
        # (elapsed == 0.0), rather than depending on a sub-tick delta.
        if time.time() - ts >= self._ttl:
            self._items.pop(rid, None)
            return None
        return pa

    def pop(self, rid: str) -> PendingAuth | None:
        # Atomic single-winner: remove-and-return in ONE dict op (atomic under the GIL for a
        # threadpool handler) BEFORE the TTL check, so two concurrent pops of the same rid can never
        # both receive the PendingAuth — the loser gets None. (A compound get()-then-pop() was a
        # TOCTOU: both callers could read the entry before either deleted it → two codes minted.)
        item = self._items.pop(rid, None)
        if item is None:
            return None
        ts, pa = item
        if time.time() - ts >= self._ttl:  # `>=`: expired at exactly the TTL boundary (see get())
            return None
        return pa
