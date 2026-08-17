"""B₁ — per-brain tamper/deletion-evident SHA-256 hash-chain over the Event log.

The seal is minted on write by ONE shared helper (stoa.events.record_event) that every Event
creator routes through, and by a before_flush backstop that seals any raw Event(...) add. verify_chain
recomputes the chain and reports the first broken link (edit / gap / reorder / dup). The chain travels
in the portable bundle and is re-verified on import.
"""
from __future__ import annotations

import uuid

from sqlalchemy import select

from stoa.events import compute_entry_hash, record_event, verify_chain
from stoa.models import Event
from stoa.repository import create_brain


def _brain(session):
    b = create_brain(session, name="B")
    session.flush()
    return b.id


def test_sequential_writes_build_a_linked_chain(db_session):
    bid = _brain(db_session)
    e0 = record_event(db_session, brain_id=bid, kind="ingest", summary="one")
    e1 = record_event(db_session, brain_id=bid, kind="query", summary="two")
    e2 = record_event(db_session, brain_id=bid, kind="curate", summary="three")

    # monotonic, gap-free seq starting at genesis 0
    assert [e0.seq, e1.seq, e2.seq] == [0, 1, 2]
    # genesis has no predecessor; each subsequent prev_hash links the prior entry_hash
    assert e0.prev_hash is None
    assert e1.prev_hash == e0.entry_hash
    assert e2.prev_hash == e1.entry_hash
    # every entry carries a 64-hex sha256
    for e in (e0, e1, e2):
        assert e.entry_hash and len(e.entry_hash) == 64
    # the recorded hash is exactly sha256(canonical(...)) — no hidden inputs (and NOT brain_id/actor_id)
    assert e1.entry_hash == compute_entry_hash(
        seq=1, ts=e1.ts, kind="query", summary="two", prev_hash=e0.entry_hash)


def test_verify_chain_ok_on_clean_chain(db_session):
    bid = _brain(db_session)
    for i in range(4):
        record_event(db_session, brain_id=bid, kind="ingest", summary=f"s{i}")
    db_session.flush()
    result = verify_chain(db_session, bid)
    assert result.ok is True
    assert result.verified_count == 4
    assert result.broken_seq is None


def test_verify_detects_edited_summary(db_session):
    """An attacker edits a sealed event's summary in the DB (out-of-band). The stored entry_hash no
    longer matches the row's contents → recompute catches it at that seq."""
    from sqlalchemy import update
    bid = _brain(db_session)
    for i in range(3):
        record_event(db_session, brain_id=bid, kind="curate", summary=f"decision {i}")
    db_session.flush()
    # tamper: rewrite seq 1's summary directly (Core UPDATE bypasses the ORM seal + the backstop)
    db_session.execute(update(Event).where(Event.brain_id == bid, Event.seq == 1)
                       .values(summary="INNOCENT-LOOKING FORGERY"))
    db_session.expire_all()

    result = verify_chain(db_session, bid)
    assert result.ok is False
    assert result.broken_seq == 1
    assert result.reason == "entry_hash_mismatch"


def test_verify_detects_deleted_middle_row_gap(db_session):
    """Deleting a middle event leaves a seq gap — the deletion is evident even though the survivors
    are each internally consistent."""
    from sqlalchemy import delete
    bid = _brain(db_session)
    for i in range(4):
        record_event(db_session, brain_id=bid, kind="ingest", summary=f"s{i}")
    db_session.flush()
    db_session.execute(delete(Event).where(Event.brain_id == bid, Event.seq == 2))
    db_session.expire_all()

    result = verify_chain(db_session, bid)
    assert result.ok is False
    assert result.reason == "sequence_gap"
    assert result.broken_seq == 2


def test_verify_detects_reordered_seq(db_session):
    """Swapping two events' seq numbers breaks the prev_hash linkage — a reorder is evident."""
    from sqlalchemy import update
    bid = _brain(db_session)
    for i in range(3):
        record_event(db_session, brain_id=bid, kind="ingest", summary=f"s{i}")
    db_session.flush()
    # swap seq 1 <-> 2 via a temporary parking value (the unique index forbids a transient collision)
    db_session.execute(update(Event).where(Event.brain_id == bid, Event.seq == 1).values(seq=99))
    db_session.execute(update(Event).where(Event.brain_id == bid, Event.seq == 2).values(seq=1))
    db_session.execute(update(Event).where(Event.brain_id == bid, Event.seq == 99).values(seq=2))
    db_session.expire_all()

    result = verify_chain(db_session, bid)
    assert result.ok is False
    assert result.reason in ("broken_link", "entry_hash_mismatch")


def test_verify_records_detects_duplicate_seq():
    """The pure record verifier flags a duplicated seq (only reachable via a crafted bundle — the DB's
    UNIQUE (brain_id, seq) index forbids a duplicate at rest)."""
    from stoa.events import _verify_records
    bid = uuid.uuid4()
    from datetime import datetime, timezone
    ts = datetime(2026, 1, 1, tzinfo=timezone.utc)
    h0 = compute_entry_hash(seq=0, ts=ts, kind="ingest", summary="a", prev_hash=None)
    recs = [
        {"brain_id": bid, "seq": 0, "actor_id": None, "ts": ts, "kind": "ingest",
         "summary": "a", "prev_hash": None, "entry_hash": h0},
        {"brain_id": bid, "seq": 0, "actor_id": None, "ts": ts, "kind": "ingest",
         "summary": "a", "prev_hash": None, "entry_hash": h0},
    ]
    result = _verify_records(recs)
    assert result.ok is False
    assert result.reason == "duplicate_seq"


def test_legacy_pre_seal_rows_do_not_break_verify(db_session):
    """Single-user upgrade path: an existing brain has pre-migration rows (seq/prev_hash/entry_hash
    NULL). They are a defined pre-seal segment — verify_chain skips them (never a break) and verifies
    the sealed segment that grows from genesis afterward."""
    from sqlalchemy import insert
    bid = _brain(db_session)
    # simulate two legacy rows written before the migration (Core insert bypasses the ORM seal)
    for k in ("ingest", "query"):
        db_session.execute(insert(Event).values(
            id=uuid.uuid4(), brain_id=bid, kind=k, summary="legacy", seq=None,
            prev_hash=None, entry_hash=None))
    db_session.flush()
    # new events seal from genesis, ignoring the NULL-seq legacy rows
    e0 = record_event(db_session, brain_id=bid, kind="curate", summary="first sealed")
    e1 = record_event(db_session, brain_id=bid, kind="curate", summary="second sealed")
    assert [e0.seq, e1.seq] == [0, 1]
    assert e0.prev_hash is None  # genesis, independent of the legacy rows

    result = verify_chain(db_session, bid)
    assert result.ok is True
    assert result.legacy_count == 2
    assert result.verified_count == 2


def test_backstop_seals_a_raw_event_add(db_session):
    """A raw Event(...) added WITHOUT record_event must still be sealed by the before_flush backstop —
    it cannot be persisted unsealed/forgeable through the ORM. And it continues the existing chain."""
    bid = _brain(db_session)
    e0 = record_event(db_session, brain_id=bid, kind="ingest", summary="via helper")
    # bypass the helper entirely
    raw = Event(brain_id=bid, kind="curate", summary="via raw add")
    db_session.add(raw)
    db_session.flush()

    assert raw.seq == 1                      # continued the chain, not reset
    assert raw.prev_hash == e0.entry_hash    # linked to the prior entry
    assert raw.entry_hash and len(raw.entry_hash) == 64
    assert verify_chain(db_session, bid).ok is True


def test_unique_seq_index_blocks_a_forked_seq(db_session):
    """The UNIQUE (brain_id, seq) index is the fork backstop: a second row claiming an existing seq
    raises IntegrityError rather than silently forking the chain."""
    from sqlalchemy import insert
    from sqlalchemy.exc import IntegrityError
    import pytest
    bid = _brain(db_session)
    record_event(db_session, brain_id=bid, kind="ingest", summary="genesis")  # seq 0
    db_session.flush()
    with pytest.raises(IntegrityError):
        db_session.execute(insert(Event).values(
            id=uuid.uuid4(), brain_id=bid, kind="ingest", summary="fork", seq=0,
            prev_hash=None, entry_hash="x" * 64))
        db_session.flush()
    db_session.rollback()


def test_concurrent_appends_do_not_fork_or_gap(db_session):
    """Two writers appending to the SAME brain concurrently (web + MCP) must not fork or gap the chain.
    The per-brain advisory lock serializes the append; the result is a single gap-free chain."""
    import threading
    from sqlalchemy.orm import Session as _Session

    engine = db_session.get_bind()
    b = create_brain(db_session, name="Concurrent")
    db_session.flush()   # assign the Python-side id default before capturing it
    bid = b.id
    db_session.commit()  # make the brain visible to the worker sessions' own connections

    per_thread = 15
    errors: list[Exception] = []

    def worker(tag: str):
        try:
            for i in range(per_thread):
                s = _Session(engine)
                try:
                    record_event(s, brain_id=bid, kind="ingest", summary=f"{tag}-{i}")
                    s.commit()
                finally:
                    s.close()
        except Exception as exc:  # noqa: BLE001 — surface in the assertion
            errors.append(exc)

    t1 = threading.Thread(target=worker, args=("A",))
    t2 = threading.Thread(target=worker, args=("B",))
    t1.start(); t2.start(); t1.join(); t2.join()
    assert not errors, f"concurrent appends raised: {errors}"

    check = _Session(engine)
    try:
        seqs = sorted(r[0] for r in check.execute(
            select(Event.seq).where(Event.brain_id == bid)).all())
        assert seqs == list(range(2 * per_thread)), "seqs must be gap-free and unique"
        assert verify_chain(check, bid).ok is True
    finally:
        check.close()


# --- the seal must NOT cover brain_id or actor_id (honest cross-instance transfer) ------------------

def test_attributed_brain_reverifies_after_actor_nulled_on_import(db_session, tmp_path):
    """(a) an attributed brain (real actor_id) exported, then imported where that identity does
    NOT exist on the destination — the importer NULLs the foreign actor by design. The seal must NOT
    cover actor_id, so the transferred chain still re-verifies OK; sealing actor_id would make an
    HONEST cross-instance transfer of an attributed brain falsely report TAMPERED."""
    from stoa.bundle.export import export_full
    from stoa.bundle.importer import import_brain
    from stoa.models import Brain, Identity
    from stoa.providers.llm import FakeLLM
    from stoa.providers.storage import FilesystemStorage

    storage = FilesystemStorage(root=str(tmp_path))
    # a real local identity that authored the events
    actor = Identity(subject="oidc|author", email="author@x.io")
    db_session.add(actor); db_session.flush()
    actor_id = actor.id
    bid = _brain(db_session)
    for i in range(3):
        record_event(db_session, brain_id=bid, kind="curate", summary=f"decision {i}",
                     actor_id=actor_id)
    db_session.flush()
    export_full(db_session, storage, bid, embedding_model_id="fake-embedding")

    # the destination lacks that identity: delete both the brain AND the authoring identity
    db_session.delete(db_session.get(Brain, bid))
    db_session.delete(db_session.get(Identity, actor_id))
    db_session.flush()

    summary = import_brain(db_session, storage, FakeLLM(responses=[]), bid)
    db_session.flush()

    # the importer NULLed the now-absent (foreign) actor ...
    assert all(e.actor_id is None
               for e in db_session.query(Event).filter_by(brain_id=bid))
    # ... yet the chain still verifies (actor_id is NOT part of the seal)
    assert summary.history_verified is True
    assert verify_chain(db_session, bid).ok is True


def test_chain_verifies_under_a_new_brain_id(db_session):
    """(b) a chain sealed under one brain re-verifies when its records are relabeled to a NEW
    brain_id (what an importer brain-remap produces). brain_id must NOT be part of the seal — the chain
    is already per-brain (verify queries one brain; seq + prev_hash give order + linkage)."""
    import uuid as _uuid
    from stoa.events import _verify_records
    bid_a = _brain(db_session)
    for i in range(3):
        record_event(db_session, brain_id=bid_a, kind="ingest", summary=f"s{i}")
    db_session.flush()
    rows = db_session.query(Event).filter_by(brain_id=bid_a).order_by(Event.seq).all()
    new_bid = _uuid.uuid4()
    recs = [{"brain_id": new_bid, "seq": e.seq, "actor_id": e.actor_id, "ts": e.ts,
             "kind": e.kind, "summary": e.summary, "prev_hash": e.prev_hash,
             "entry_hash": e.entry_hash} for e in rows]
    assert _verify_records(recs).ok is True


# --- Bundle travel + server-side re-verification -----------------------------------------------------

def test_chain_travels_and_reverifies_through_export_import(db_session, tmp_path):
    """The seal rides the portable bundle and re-verifies server-side after import (none-mode / NULL
    actor — the common self-host case, so no actor-scoping interaction)."""
    from stoa.bundle import layout, serialize
    from stoa.bundle.export import export_full
    from stoa.bundle.importer import import_brain
    from stoa.models import Brain
    from stoa.providers.llm import FakeLLM
    from stoa.providers.storage import FilesystemStorage

    storage = FilesystemStorage(root=str(tmp_path))
    bid = _brain(db_session)
    for i in range(3):
        record_event(db_session, brain_id=bid, kind="ingest", summary=f"event {i}")
    db_session.flush()
    export_full(db_session, storage, bid, embedding_model_id="fake-embedding")

    # events.jsonl carries the chain fields, in seq-ASC (chain) order
    recs = serialize.load_jsonl(storage.get(layout.graph_key(bid, "events")))
    assert [r["seq"] for r in recs] == [0, 1, 2]
    assert all(r["entry_hash"] and len(r["entry_hash"]) == 64 for r in recs)
    assert recs[0]["prev_hash"] is None and recs[1]["prev_hash"] == recs[0]["entry_hash"]

    # delete + rebuild from the bundle
    db_session.delete(db_session.get(Brain, bid)); db_session.flush()
    summary = import_brain(db_session, storage, FakeLLM(responses=[]), bid)
    db_session.flush()

    # the transferred chain re-verifies server-side
    assert summary.history_verified is True
    assert verify_chain(db_session, bid).ok is True
    assert [e.seq for e in db_session.query(Event).filter_by(brain_id=bid).order_by(Event.seq)] == [0, 1, 2]


def test_crafted_bundle_with_doctored_event_is_caught_server_side(db_session, tmp_path):
    """A crafted bundle edits an event's summary AND recomputes THAT row's entry_hash so it looks
    internally consistent ('plausible-looking hash'). The server does NOT trust client hashes: it
    recomputes the whole chain, and the tamper surfaces because the NEXT event's prev_hash still points
    at the ORIGINAL entry_hash — a broken link. Import records history_verified=False."""
    from datetime import datetime as _datetime
    from stoa.bundle import layout, serialize
    from stoa.bundle.export import export_full
    from stoa.bundle.importer import import_brain
    from stoa.models import Brain
    from stoa.providers.llm import FakeLLM
    from stoa.providers.storage import FilesystemStorage

    storage = FilesystemStorage(root=str(tmp_path))
    bid = _brain(db_session)
    for i in range(3):
        record_event(db_session, brain_id=bid, kind="curate", summary=f"decision {i}")
    db_session.flush()
    export_full(db_session, storage, bid, embedding_model_id="fake-embedding")

    # doctor seq 0's summary and forge a plausible per-row entry_hash for the doctored content
    recs = serialize.load_jsonl(storage.get(layout.graph_key(bid, "events")))
    victim = next(r for r in recs if r["seq"] == 0)
    victim["summary"] = "FORGED — nothing to see here"
    victim["entry_hash"] = compute_entry_hash(
        seq=0, ts=_datetime.fromisoformat(victim["ts"]),
        kind=victim["kind"], summary=victim["summary"], prev_hash=None)
    storage.put(layout.graph_key(bid, "events"), serialize.dump_jsonl(recs))

    db_session.delete(db_session.get(Brain, bid)); db_session.flush()
    summary = import_brain(db_session, storage, FakeLLM(responses=[]), bid)
    db_session.flush()

    assert summary.history_verified is False        # tamper detected on import
    # the break shows at the NEXT link (seq 1's prev_hash no longer matches the doctored seq 0)
    assert verify_chain(db_session, bid).ok is False


def test_bundle_tail_truncation_is_caught_by_manifest_count(db_session, tmp_path):
    """Dropping the NEWEST sealed events leaves a contiguous 0..k prefix that still verifies OK
    on its own — the seal alone cannot detect a truncated tail. The export manifest records the event
    count, so a mismatch between the imported event-record count and the manifest count folds into
    history_verified=False (catches accidental truncation / partial transfer)."""
    from stoa.bundle import layout, serialize
    from stoa.bundle.export import export_full
    from stoa.bundle.importer import import_brain
    from stoa.models import Brain
    from stoa.providers.llm import FakeLLM
    from stoa.providers.storage import FilesystemStorage

    storage = FilesystemStorage(root=str(tmp_path))
    bid = _brain(db_session)
    for i in range(4):
        record_event(db_session, brain_id=bid, kind="ingest", summary=f"s{i}")
    db_session.flush()
    export_full(db_session, storage, bid, embedding_model_id="fake-embedding")

    # drop the newest event from events.jsonl but LEAVE the manifest count (=4) untouched
    key = layout.graph_key(bid, "events")
    recs = [r for r in serialize.load_jsonl(storage.get(key)) if r["seq"] != 3]  # keep 0..2 (a prefix)
    storage.put(key, serialize.dump_jsonl(recs))

    db_session.delete(db_session.get(Brain, bid)); db_session.flush()
    summary = import_brain(db_session, storage, FakeLLM(responses=[]), bid)
    db_session.flush()

    # the surviving 0..2 chain is internally consistent, yet the count no longer matches the manifest
    assert verify_chain(db_session, bid).ok is True     # the prefix verifies on its own ...
    assert summary.history_verified is False            # ... yet truncation is caught via the count


def test_import_does_not_rewrite_another_brains_event(db_session, tmp_path):
    """The events pass upserts by event id resolved across ALL brains. A crafted bundle whose
    event id collides with ANOTHER brain's event must NOT rewrite (or re-parent) that other brain's
    row — mirror the claims pass's `target.brain_id == brain_id` guard."""
    from stoa.bundle import layout, serialize
    from stoa.bundle.export import export_full
    from stoa.bundle.importer import import_brain
    from stoa.models import Brain
    from stoa.providers.llm import FakeLLM
    from stoa.providers.storage import FilesystemStorage

    storage = FilesystemStorage(root=str(tmp_path))
    # brain B — the victim, with one sealed event
    bid_b = _brain(db_session)
    victim = record_event(db_session, brain_id=bid_b, kind="curate", summary="B's private decision")
    db_session.flush()
    victim_id, victim_bid = victim.id, victim.brain_id

    # brain A — exported, then its bundle is doctored to collide one event id with B's event id
    bid_a = _brain(db_session)
    for i in range(2):
        record_event(db_session, brain_id=bid_a, kind="ingest", summary=f"A{i}")
    db_session.flush()
    export_full(db_session, storage, bid_a, embedding_model_id="fake-embedding")
    key = layout.graph_key(bid_a, "events")
    recs = serialize.load_jsonl(storage.get(key))
    recs[0]["id"] = str(victim_id)      # collide with B's event id
    recs[0]["summary"] = "STOLEN"
    storage.put(key, serialize.dump_jsonl(recs))

    # delete + rebuild brain A from the doctored bundle
    db_session.delete(db_session.get(Brain, bid_a)); db_session.flush()
    import_brain(db_session, storage, FakeLLM(responses=[]), bid_a)
    db_session.flush()

    # B's event is untouched: still B's brain, original summary (not re-parented / rewritten)
    db_session.expire_all()
    v = db_session.get(Event, victim_id)
    assert v.brain_id == victim_bid
    assert v.summary == "B's private decision"


# --- Re-attack: imported events must be inserted VERBATIM (the backstop must never re-seal them) -----

def test_mixed_legacy_and_sealed_bundle_imports_verbatim(db_session, tmp_path):
    """B₁ re-attack (HIGH, fail-closed crash): a MIXED brain — a pre-0033 legacy row (seq=NULL) plus
    sealed events (seq 0..k) — must import VERBATIM. The before_flush backstop must NOT re-seal the
    imported legacy row: re-sealing would assign it seq 0 and COLLIDE with the bundle's own sealed
    genesis (also seq 0) → IntegrityError on uq_events_brain_seq, breaking /rebuild + cross-instance
    transfer for every mixed brain. After import: no crash, verify OK, the legacy row STAYS seq=NULL
    (never rewritten), the sealed rows KEEP their bundle seqs."""
    from sqlalchemy import insert
    from stoa.bundle.export import export_full
    from stoa.bundle.importer import import_brain
    from stoa.models import Brain
    from stoa.providers.llm import FakeLLM
    from stoa.providers.storage import FilesystemStorage

    storage = FilesystemStorage(root=str(tmp_path))
    bid = _brain(db_session)
    # a pre-0033 legacy row (seq/prev_hash/entry_hash NULL) — Core insert bypasses the ORM seal
    db_session.execute(insert(Event).values(
        id=uuid.uuid4(), brain_id=bid, kind="ingest", summary="legacy pre-seal",
        seq=None, prev_hash=None, entry_hash=None))
    db_session.flush()
    # then sealed events grow from genesis (seq 0,1,2), ignoring the legacy NULL-seq row
    for i in range(3):
        record_event(db_session, brain_id=bid, kind="curate", summary=f"decision {i}")
    db_session.flush()
    export_full(db_session, storage, bid, embedding_model_id="fake-embedding")

    # rebuild into the (now-fresh) brain from the bundle — MUST NOT raise IntegrityError
    db_session.delete(db_session.get(Brain, bid)); db_session.flush()
    summary = import_brain(db_session, storage, FakeLLM(responses=[]), bid)
    db_session.flush()

    assert summary.history_verified is True
    result = verify_chain(db_session, bid)
    assert result.ok is True
    assert result.legacy_count == 1          # the legacy row stayed legacy (NOT fabricated into a seq)
    assert result.verified_count == 3        # the 3 sealed rows verify as a proper chain

    rows = db_session.query(Event).filter_by(brain_id=bid).all()
    assert sum(1 for e in rows if e.seq is None) == 1                 # legacy row still seq=NULL
    assert sorted(e.seq for e in rows if e.seq is not None) == [0, 1, 2]  # sealed seqs preserved


def test_pure_legacy_bundle_imports_verbatim_not_resealed(db_session, tmp_path):
    """A bundle of ONLY legacy (seq=NULL) rows must import VERBATIM — the backstop must not fabricate
    import-time seqs. verify_chain reports them as the pre-seal legacy segment (legacy_count), never a
    fabricated sealed chain."""
    from sqlalchemy import insert
    from stoa.bundle.export import export_full
    from stoa.bundle.importer import import_brain
    from stoa.models import Brain
    from stoa.providers.llm import FakeLLM
    from stoa.providers.storage import FilesystemStorage

    storage = FilesystemStorage(root=str(tmp_path))
    bid = _brain(db_session)
    for k in ("ingest", "query", "curate"):
        db_session.execute(insert(Event).values(
            id=uuid.uuid4(), brain_id=bid, kind=k, summary=f"legacy {k}",
            seq=None, prev_hash=None, entry_hash=None))
    db_session.flush()
    export_full(db_session, storage, bid, embedding_model_id="fake-embedding")

    db_session.delete(db_session.get(Brain, bid)); db_session.flush()
    summary = import_brain(db_session, storage, FakeLLM(responses=[]), bid)
    db_session.flush()

    assert summary.history_verified is True
    result = verify_chain(db_session, bid)
    assert result.ok is True
    assert result.legacy_count == 3          # all three stay legacy (not fabricated sealed seqs)
    assert result.verified_count == 0
    assert all(e.seq is None for e in db_session.query(Event).filter_by(brain_id=bid))
