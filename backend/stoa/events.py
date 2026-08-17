"""B₁ — the per-brain, tamper/deletion-evident SHA-256 hash-chain over the ``Event`` log.

Why an Event-log chain (not a claims chain): the seal is a TRUST/PORTABILITY signal, not an accuracy
mechanism. It makes a brain's *history* (what happened, when, in what order) TAMPER-EVIDENT — an at-rest
edit, a deleted middle row, or a reorder can't happen silently — with ZERO change to how claims/nodes/
edges are stored. It travels in the portable bundle so a recipient can re-verify an imported brain
server-side.

Threat model — what "tamper-EVIDENT" does and does NOT mean (be honest; do not overclaim):
  * DETECTS (recompute catches it): an edited ``summary``/``kind``/``ts`` (entry_hash mismatch); a
    deleted or inserted MIDDLE row (seq gap / broken prev_hash link); a reordered or duplicated seq.
  * DOES NOT detect (residuals of an UNSIGNED chain — no secret key, so anyone can compute a valid hash):
      (i)  A whole-chain RE-SEAL by a party who controls the bundle. An attacker who edits events and
           then recomputes seq/prev_hash/entry_hash for the ENTIRE chain from scratch produces a chain
           that recomputes clean — the seal proves internal consistency, NOT authorship.
      (ii) TRUNCATION of the NEWEST events (or of the whole sealed segment): a contiguous ``0..k`` prefix
           still verifies OK on its own, because nothing in the chain records how long it "should" be.
           The importer's manifest-count guard (bundle/importer.py) catches ACCIDENTAL truncation
           / partial transfer, but a party who controls the bundle can also rewrite that count.
      (iii) ORIGIN / LOCATION. The seal binds a chain's INTERNAL consistency, NOT where it came from:
           ``brain_id`` is deliberately NOT sealed (by design), so a chain sealed in brain A re-verifies
           verbatim after being relabeled to brain B (exactly what an honest importer does). "history
           verified ✓" therefore means "this history is internally intact," NOT "this history ORIGINATED
           in THIS brain / on THIS instance."
  Closing residual (i)/(ii) requires AUTHENTICATING the head — signing the tip hash with a key the
  verifier trusts (future / the managed tier); closing (iii) additionally requires binding the signed
  identity to the origin. Both are out of scope for the OSS at-rest seal.

Design (the load-bearing parts a red-team will probe):

* ONE chokepoint seals every event. ``record_event`` is the shared helper every ``Event(...)`` creator
  routes through. A ``before_flush`` backstop (``_seal_new_events``) additionally seals ANY raw
  ``Event(...)`` that reaches a flush unsealed (``seq is None``) — so a future code path (or a test) that
  forgets the helper still cannot persist an unsealed/forgeable event through the ORM. The two compose:
  the helper sets the fields and flushes eagerly, so at flush time the backstop sees an already-sealed
  row and skips it. The ONE exception is a bundle-imported event: the importer marks it verbatim (see
  ``IMPORTED_VERBATIM_ATTR``) so the backstop preserves its transferred chain exactly — it must not
  re-seal a row that came from an import.

* Serialization / concurrency. Appends to ONE brain are serialized by a Postgres transaction-scoped
  advisory lock keyed on the brain id (``pg_advisory_xact_lock``): a second writer for the same brain
  blocks until the first transaction commits/rolls back, then reads the true tail — so two concurrent
  writers (web + MCP) can neither fork nor gap the chain. The UNIQUE ``(brain_id, seq)`` index is the
  belt-and-suspenders backstop: if two writers ever raced to the same seq anyway (e.g. a non-Postgres
  backend with no advisory lock), the loser's INSERT raises ``IntegrityError`` rather than corrupting the
  chain. NULL seqs are DISTINCT in SQL, so legacy pre-seal rows never trip it.

* Legacy / genesis. An existing brain upgraded in place has rows with ``seq = NULL``. They are a defined
  "pre-seal" segment: ``verify_chain`` skips them (reports a ``legacy_count``, never a break) and verifies
  the SEALED segment (``seq NOT NULL``) as a proper chain rooted at genesis (seq 0, ``prev_hash NULL``).
  Legacy rows are NEVER rewritten — not by the in-place upgrade (byte-safe for a single user) and not by
  bundle import (the importer marks imported rows verbatim, so a legacy bundle row STAYS ``seq NULL``
  instead of being re-sealed; see ``_seal_new_events``). So a MIXED brain (legacy + sealed) round-trips
  through export→import with its legacy segment and its sealed seqs both intact.

* Canonical serialization. ``compute_entry_hash`` hashes a sorted-key JSON object of exactly
  ``(seq, ts, kind, summary, prev_hash)`` — deliberately NOT ``brain_id`` or ``actor_id`` (by design): the
  chain is already per-brain (``verify_chain`` recomputes one brain's rows) and the importer legitimately
  rewrites both fields on an honest transfer (remap brain_id to the dest brain; NULL a foreign actor), so
  sealing them would flag an honest cross-instance transfer as TAMPERED. JSON string-escaping makes the
  encoding unambiguous (no delimiter-injection via a crafted ``summary``); ``ts`` is normalized to UTC
  isoformat so it round-trips byte-identically through export→import.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from stoa.models import Event

# A fixed int4 namespace for the per-brain advisory lock (so a brain-id hash can't collide with another
# subsystem's advisory lock key). ASCII "STOA" — fits a signed int4.
_ADVISORY_NS = 0x53544F41  # 1_398_032_705

# Transient marker the bundle importer sets on every Event it inserts VERBATIM from a bundle, so the
# before_flush backstop leaves it EXACTLY as supplied (see `_seal_new_events` + bundle/importer.py). A
# sealed bundle row keeps its transferred seq/prev_hash/entry_hash (already skipped, since seq is set); a
# LEGACY (seq NULL) bundle row STAYS legacy — the backstop must NOT re-seal it. Re-sealing an imported
# legacy row would (a) on a MIXED brain (legacy + sealed) assign it seq 0, colliding with the bundle's
# own sealed genesis → IntegrityError on uq_events_brain_seq, breaking /rebuild + cross-instance transfer,
# and (b) on a pure-legacy bundle fabricate import-time seqs. It is a plain (non-mapped) Python attribute
# → never persisted; consulted only in-memory during the importing flush.
IMPORTED_VERBATIM_ATTR = "_stoa_import_verbatim"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _canonical_ts(ts: datetime) -> str:
    """UTC isoformat, stable across store→export→import→recompute. A naive datetime is assumed UTC."""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc).isoformat()


def compute_entry_hash(*, seq: int, ts: datetime, kind: str,
                       summary: str, prev_hash: str | None) -> str:
    """The seal: ``sha256(canonical(seq, ts, kind, summary, prev_hash))`` as 64-hex.

    Deliberately seals ONLY the fields whose alteration is a tamper we must catch — NOT ``brain_id`` or
    ``actor_id`` (by design): the chain is already per-brain (``verify_chain`` recomputes ONE brain's rows;
    ``seq`` + ``prev_hash`` give order + linkage), and the importer LEGITIMATELY rewrites both on an
    honest transfer — it remaps ``brain_id`` to the destination brain and NULLs a foreign ``actor_id``
    that doesn't exist locally. Sealing a field the importer rewrites would make an honest cross-instance
    transfer of an attributed brain falsely report "TAMPERED." What stays sealed still detects every
    required tamper: an edited ``summary``/``kind``/``ts`` → hash mismatch; a deleted middle row → seq
    gap; a reordered/duplicated seq → duplicate/broken-link.

    Pure + deterministic. A sorted-key JSON object is the canonical form — JSON escapes the strings, so a
    ``summary`` containing separators/control chars can't shift field boundaries (no ambiguity attack)."""
    payload = json.dumps(
        {
            "seq": int(seq),
            "ts": _canonical_ts(ts),
            "kind": kind or "",
            "summary": summary or "",
            "prev_hash": prev_hash,
        },
        ensure_ascii=True, separators=(",", ":"), sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _lock_brain(session: Session, brain_id) -> None:
    """Serialize per-brain appends: a transaction-scoped advisory lock keyed on the brain id (Postgres
    only). A second writer for the same brain BLOCKS until the first transaction ends, then reads the
    true tail — so concurrent writers (web + MCP) neither fork nor gap the chain. A no-op on a
    non-Postgres backend, where the UNIQUE (brain_id, seq) index is the fork guard instead.

    ISOLATION ASSUMPTION: correctness here relies on READ COMMITTED (Postgres' default, and stoa's).
    Once the lock is held, ``_db_tail`` reads the just-committed true tail of the prior holder — which
    holds under READ COMMITTED. Under a stricter level (REPEATABLE READ / SERIALIZABLE) a snapshot taken
    before the lock could hide that committed tail; stoa never raises the isolation level for these
    appends, so this is a documented assumption, not a live bug."""
    bind = session.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return
    # hashtext(brain) → int4 keyspace; the 2-arg form namespaces it under _ADVISORY_NS.
    session.execute(
        text("SELECT pg_advisory_xact_lock(:ns, hashtext(:b))"),
        {"ns": _ADVISORY_NS, "b": str(brain_id)},
    )


def _db_tail(session: Session, brain_id) -> tuple[int, str | None]:
    """The current SEALED tail for a brain from the DB: ``(max_seq, entry_hash_at_max)``, or
    ``(-1, None)`` when the brain has no sealed rows yet (genesis / legacy-only)."""
    row = session.execute(
        select(Event.seq, Event.entry_hash)
        .where(Event.brain_id == brain_id, Event.seq.is_not(None))
        .order_by(Event.seq.desc())
        .limit(1)
    ).first()
    if row is None:
        return -1, None
    return int(row[0]), row[1]


def record_event(session: Session, *, brain_id, kind: str, summary: str = "",
                 actor_id=None, ts: datetime | None = None) -> Event:
    """The single Event-minting chokepoint: append ONE sealed event to ``brain_id``'s chain.

    Serializes the per-brain append (advisory lock), reads the true tail, assigns the next ``seq`` +
    ``prev_hash``, computes ``entry_hash`` over the SAME ``ts`` it stores (so a later recompute matches),
    adds the row, and flushes it — so the next append in this transaction sees it, and any UNIQUE
    (brain_id, seq) race surfaces immediately. Runs inside the caller's transaction (no commit)."""
    _lock_brain(session, brain_id)
    tail_seq, tail_hash = _db_tail(session, brain_id)
    seq = tail_seq + 1
    ts = ts or _now()
    entry_hash = compute_entry_hash(seq=seq, ts=ts, kind=kind, summary=summary, prev_hash=tail_hash)
    ev = Event(brain_id=brain_id, kind=kind, summary=summary, actor_id=actor_id, ts=ts,
               seq=seq, prev_hash=tail_hash, entry_hash=entry_hash)
    session.add(ev)
    session.flush()
    return ev


def _seal_new_events(session: Session, flush_context, instances) -> None:
    """before_flush backstop: seal any NEW ``Event`` that reached a flush unsealed (``seq is None``).

    This is defense-in-depth against a code path that constructs ``Event(...)`` directly and adds it
    without ``record_event`` — it makes an unsealed/forgeable event structurally un-persistable through
    the ORM. Two classes of row are NEVER (re-)sealed here:
      * Events already sealed by ``record_event`` (``seq`` set) — skipped, so no double-seal.
      * BUNDLE-IMPORTED events — the importer marks each with the ``IMPORTED_VERBATIM_ATTR`` transient
        flag so its transferred chain is preserved EXACTLY as supplied for server-side re-verification.
        A sealed imported row keeps its bundle ``seq``/``prev_hash``/``entry_hash``; a LEGACY imported
        row (``seq NULL``) STAYS legacy (a pre-seal segment ``verify_chain`` skips) rather than being
        rewritten. Re-sealing an imported legacy row would collide with the bundle's own sealed genesis
        on a MIXED brain (IntegrityError on the UNIQUE ``(brain_id, seq)``) and fabricate import-time
        seqs on a pure-legacy bundle. Legacy rows are NEVER rewritten.

    A FRESH app-created event still seals normally: only the importer sets the marker, so a plain
    ``Event(...)`` add anywhere else is sealed exactly as before.

    CAVEAT (scope of the backstop): this fires on ``before_flush``, so it only sees ORM-TRACKED inserts
    (objects in ``session.new``). A Core bulk write that goes STRAIGHT to SQL — ``session.execute(
    insert(Event), ...)`` or ``session.bulk_insert_mappings(Event, ...)`` — bypasses the unit of work
    and thus BYPASSES this seal entirely, persisting an unsealed (seq-NULL) or attacker-shaped row. Do
    NOT add such a path for events; mint every event through ``record_event`` (or a plain ORM add)."""
    unsealed = [o for o in session.new
                if isinstance(o, Event) and o.seq is None
                and not getattr(o, IMPORTED_VERBATIM_ATTR, False)]
    if not unsealed:
        return
    by_brain: dict[object, list[Event]] = defaultdict(list)
    for ev in unsealed:
        by_brain[ev.brain_id].append(ev)
    for brain_id, evs in by_brain.items():
        _lock_brain(session, brain_id)
        tail_seq, tail_hash = _db_tail(session, brain_id)
        # Deterministic order among events sharing THIS flush (ts primary, id tiebreak).
        for ev in sorted(evs, key=lambda e: ((e.ts or _now()), str(e.id))):
            if ev.ts is None:
                ev.ts = _now()
            tail_seq += 1
            ev.seq = tail_seq
            ev.prev_hash = tail_hash
            ev.entry_hash = compute_entry_hash(
                seq=tail_seq, ts=ev.ts, kind=ev.kind, summary=ev.summary, prev_hash=tail_hash)
            tail_hash = ev.entry_hash


# Register the backstop ONCE, session-wide. Imported at the bottom of stoa.models so it is always
# registered wherever the ORM is used (tests build the schema via create_all before create_app runs).
event.listen(Session, "before_flush", _seal_new_events)


# --- Verification ------------------------------------------------------------------------------------

@dataclass
class ChainVerification:
    """The result of recomputing a brain's chain. ``ok`` is True IFF the sealed segment is intact.

    Distinguishes the failure modes it is designed to catch: an edited field (``entry_hash`` recompute
    mismatch), a deleted middle row (``seq`` gap), and a reordered/duplicated seq (duplicate seq, or a
    broken ``prev_hash`` link). ``legacy_count`` = pre-seal (NULL-seq) rows, which are never a break."""
    ok: bool
    verified_count: int = 0
    legacy_count: int = 0
    total: int = 0
    broken_seq: int | None = None
    reason: str = ""
    detail: str = ""


def _verify_records(records: list[dict]) -> ChainVerification:
    """Verify a list of event RECORDS (dicts: seq, actor_id, ts, kind, summary, prev_hash, entry_hash,
    brain_id). Shared by ``verify_chain`` (fed stored rows) AND import-time re-verification (fed bundle
    records) so the two can never diverge. Records with ``seq is None`` are the pre-seal legacy segment."""
    legacy = [r for r in records if r.get("seq") is None]
    sealed = sorted((r for r in records if r.get("seq") is not None), key=lambda r: r["seq"])
    total = len(records)
    prev_hash: str | None = None
    expected_seq = 0
    seen: set[int] = set()
    for i, r in enumerate(sealed):
        seq = int(r["seq"])
        if seq in seen:
            return ChainVerification(ok=False, verified_count=i, legacy_count=len(legacy),
                                     total=total, broken_seq=seq, reason="duplicate_seq",
                                     detail=f"seq {seq} appears more than once (reorder/duplication)")
        seen.add(seq)
        if seq != expected_seq:
            return ChainVerification(ok=False, verified_count=i, legacy_count=len(legacy),
                                     total=total, broken_seq=expected_seq, reason="sequence_gap",
                                     detail=f"expected seq {expected_seq} but found {seq} "
                                            f"(a middle event was deleted or reordered)")
        if r.get("prev_hash") != prev_hash:
            return ChainVerification(ok=False, verified_count=i, legacy_count=len(legacy),
                                     total=total, broken_seq=seq, reason="broken_link",
                                     detail=f"prev_hash at seq {seq} does not match the prior entry "
                                            f"(an event was reordered, inserted, or removed)")
        recomputed = compute_entry_hash(
            seq=seq, ts=r["ts"], kind=r.get("kind", ""), summary=r.get("summary", ""),
            prev_hash=prev_hash)
        if recomputed != r.get("entry_hash"):
            return ChainVerification(ok=False, verified_count=i, legacy_count=len(legacy),
                                     total=total, broken_seq=seq, reason="entry_hash_mismatch",
                                     detail=f"entry_hash at seq {seq} does not match its contents "
                                            f"(a field was edited after it was sealed)")
        prev_hash = r["entry_hash"]
        expected_seq = seq + 1
    return ChainVerification(ok=True, verified_count=len(sealed), legacy_count=len(legacy), total=total)


def _event_to_record(e: Event) -> dict:
    return {"brain_id": e.brain_id, "seq": e.seq, "actor_id": e.actor_id, "ts": e.ts,
            "kind": e.kind, "summary": e.summary, "prev_hash": e.prev_hash,
            "entry_hash": e.entry_hash}


def verify_chain(session: Session, brain_id) -> ChainVerification:
    """Recompute ``brain_id``'s stored chain and report OK, or the FIRST broken link. Read-only."""
    rows = session.execute(
        select(Event).where(Event.brain_id == brain_id)
    ).scalars().all()
    return _verify_records([_event_to_record(e) for e in rows])
