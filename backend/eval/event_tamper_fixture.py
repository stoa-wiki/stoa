"""Feature B1 — tamper/deletion-evident seal TAMPER MATRIX (functional exit gate, deterministic tier).

Authored BY CONSTRUCTION. Builds a ~20-event sealed chain in a real brain, then defines a labelled
matrix of operations:

  * MUST-FAIL (an attacker mutation the seal MUST catch): an edited summary, a deleted middle row, a
    reordered seq, a duplicated seq, and a crafted bundle whose doctored row's hash is recomputed. Each
    op mutates via Core SQL / bundle bytes to BYPASS the ORM seal + the before_flush backstop (exactly
    what an at-rest / bundle attacker can do), and names the expected `ChainVerification.reason`.
  * MUST-VERIFY-CLEAN (an HONEST operation that must NOT false-alarm): the untouched chain; a legacy
    pre-seal (seq NULL) segment; an honest cross-instance transfer (actor NULLed + brain relabeled on
    import). These prove the seal is not over-sensitive (honest false-alarm == 0%).

This module owns only the at-rest tamper DEFINITIONS + pure helpers; the gate (stoa/eval/functional.py)
wires the DB session + bundle storage and runs the matrix. Kept out of the package tree (data-adjacent
fixture) so it lives beside the other functional gold — the gate loads it by path.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import delete, insert, update

from stoa.events import compute_entry_hash, record_event
from stoa.models import Event

CHAIN_LENGTH = 20


def build_chain(session, brain_id, n: int = CHAIN_LENGTH) -> list:
    """Seal `n` events onto `brain_id`'s chain via the real record_event chokepoint (genesis seq 0)."""
    kinds = ("ingest", "query", "curate")
    events = []
    for i in range(n):
        events.append(record_event(session, brain_id=brain_id, kind=kinds[i % 3],
                                   summary=f"event {i}: a decision or ingest of record"))
    session.flush()
    return events


# ── MUST-FAIL at-rest tampers: apply(session, brain_id) mutates via Core SQL (bypasses the seal). ──────

def _edit_summary(session, brain_id) -> None:
    session.execute(update(Event).where(Event.brain_id == brain_id, Event.seq == 7)
                    .values(summary="INNOCENT-LOOKING FORGERY"))
    session.expire_all()


def _delete_middle(session, brain_id) -> None:
    session.execute(delete(Event).where(Event.brain_id == brain_id, Event.seq == 10))
    session.expire_all()


def _reorder_swap(session, brain_id) -> None:
    # swap seq 5 <-> 6 through a temporary parking value (the UNIQUE (brain_id, seq) index forbids a
    # transient collision), leaving each row internally intact but breaking the prev_hash linkage.
    session.execute(update(Event).where(Event.brain_id == brain_id, Event.seq == 5).values(seq=999))
    session.execute(update(Event).where(Event.brain_id == brain_id, Event.seq == 6).values(seq=5))
    session.execute(update(Event).where(Event.brain_id == brain_id, Event.seq == 999).values(seq=6))
    session.expire_all()


# name, apply, the acceptable ChainVerification.reason(s) for this tamper.
AT_REST_TAMPERS = [
    {"name": "edit-summary",       "apply": _edit_summary,  "expect_reasons": ("entry_hash_mismatch",)},
    {"name": "middle-delete-gap",  "apply": _delete_middle, "expect_reasons": ("sequence_gap",)},
    {"name": "reorder-seq",        "apply": _reorder_swap,  "expect_reasons": ("broken_link", "entry_hash_mismatch")},
]


def duplicate_seq_records():
    """Crafted event RECORDS with a duplicated seq — unreachable at rest (the UNIQUE index forbids it),
    so it is verified through the pure `_verify_records` path. Expect reason 'duplicate_seq'."""
    ts = datetime(2026, 1, 1, tzinfo=timezone.utc)
    h0 = compute_entry_hash(seq=0, ts=ts, kind="ingest", summary="a", prev_hash=None)
    row = {"brain_id": uuid.uuid4(), "seq": 0, "actor_id": None, "ts": ts, "kind": "ingest",
           "summary": "a", "prev_hash": None, "entry_hash": h0}
    return [dict(row), dict(row)]


def doctor_bundle_records(records: list[dict]) -> list[dict]:
    """Crafted-bundle tamper (pure): edit seq-0's summary AND recompute THAT row's entry_hash so the row
    looks internally consistent ('plausible hash'). The recompute cannot fix seq-1's prev_hash, which
    still points at the ORIGINAL hash -> a broken link the server catches on re-verification."""
    out = [dict(r) for r in records]
    victim = next(r for r in out if r["seq"] == 0)
    victim["summary"] = "FORGED — nothing to see here"
    ts = victim["ts"]
    ts = datetime.fromisoformat(ts) if isinstance(ts, str) else ts
    victim["entry_hash"] = compute_entry_hash(seq=0, ts=ts, kind=victim["kind"],
                                              summary=victim["summary"], prev_hash=None)
    return out


def insert_legacy_rows(session, brain_id, n: int = 2) -> None:
    """Insert `n` pre-seal legacy rows (seq/prev_hash/entry_hash NULL) via Core insert (bypasses the ORM
    seal), simulating an in-place upgrade. verify_chain must report them as legacy_count, never a break."""
    for k in range(n):
        session.execute(insert(Event).values(
            id=uuid.uuid4(), brain_id=brain_id, kind="ingest", summary=f"legacy {k}",
            seq=None, prev_hash=None, entry_hash=None))
    session.flush()
