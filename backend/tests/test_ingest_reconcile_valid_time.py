"""Bitemporal-lite: the reconcile CONTRADICTS-consequence decision, end-to-end
through commit. reconcile.py still only DETECTS (sets contradicts_existing_id from the LLM verdict);
the valid-time DECISION (coexist / truncate / supersede / same-window-conflict) lives at the commit
supersede path (pipeline.py). Graceful degradation is the load-bearing guarantee: no dates ⇒
byte-identical to today's CONTRADICTS→supersede. Cross-domain parity proves ZERO domain-specific code.

Every fact is driven through a REAL FakeLLM over the real extract→reconcile→commit pipeline."""
from datetime import datetime, timezone
import json

import pytest

from stoa.config import Settings
from stoa.ingest.pipeline import ingest
from stoa.ingest.reconcile import reconcile
from stoa.ingest.schemas import ExtractionResult, ExtractedClaim, ExtractedEntity
from stoa.models import Claim, Node
from stoa.providers.document import MarkItDownConverter
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain


def _utc(y, m=1, d=1):
    return datetime(y, m, d, tzinfo=timezone.utc)


def _extraction(entity, text, *, vf=None, vt=None, prec=None, etype="person", quote=""):
    claim = {"entity": entity, "text": text, "quote": quote,
             "valid_from": vf, "valid_to": vt, "valid_precision": prec}
    return json.dumps({"entities": [{"name": entity, "type": etype, "summary": ""}],
                       "relationships": [], "claims": [claim]})


def _ingest(session, bid, tmp, responses, raw):
    settings = Settings(_env_file=None, storage_fs_root=str(tmp))
    return ingest(session=session, settings=settings, storage=FilesystemStorage(root=str(tmp)),
                  converter=MarkItDownConverter(), llm=FakeLLM(responses=responses), brain_id=bid,
                  filename="s.txt", raw_bytes=raw.encode(), context_note="n", description="d",
                  denoise=False, mode="auto")


def _claims(session, bid):
    return session.query(Claim).filter_by(brain_id=bid).all()


def _by_text(session, bid, text):
    return session.query(Claim).filter_by(brain_id=bid, text=text).one()


# ── reconcile only DETECTS; it also THREADS the parsed validity onto the PlannedClaim ─────────────────
def test_reconcile_threads_parsed_validity_onto_planned_claim(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    extraction = ExtractionResult(
        entities=[ExtractedEntity(name="Alice", type="person")],
        claims=[ExtractedClaim(entity="Alice", text="CEO", valid_from="2018", valid_to="2022",
                               valid_precision="year")])
    plan = reconcile(db_session, b.id, extraction, FakeLLM(responses=[]),
                     settings=Settings(_env_file=None))
    pc = plan.claims[0]
    assert pc.valid_from == _utc(2018) and pc.valid_to == _utc(2022) and pc.valid_precision == "year"


def test_reconcile_rejects_relative_date_leaves_planned_claim_undated(db_session):
    # The O2 guard end-to-end through reconcile: a relative string never becomes a stored date.
    b = create_brain(db_session, name="B"); db_session.flush()
    extraction = ExtractionResult(
        entities=[ExtractedEntity(name="Alice", type="person")],
        claims=[ExtractedClaim(entity="Alice", text="CEO", valid_from="recently",
                               valid_to="last year", valid_precision="year")])
    plan = reconcile(db_session, b.id, extraction, FakeLLM(responses=[]),
                     settings=Settings(_env_file=None))
    pc = plan.claims[0]
    assert pc.valid_from is None and pc.valid_to is None and pc.valid_precision is None


# ── a committed claim STORES its validity (for the timeline), even with no contradiction ──────────────
def test_dated_claim_stores_validity_on_commit(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Alice", "Alice was CEO", vf="2018", vt="2022", prec="year")],
            "Alice was CEO from 2018 to 2022.")
    c = _claims(db_session, b.id)[0]
    assert c.valid_from == _utc(2018) and c.valid_to == _utc(2022) and c.valid_precision == "year"


# ── GRACEFUL DEGRADATION: no dates ⇒ byte-identical to today's CONTRADICTS→supersede ──────────────────
def test_no_dates_contradiction_supersedes_exactly_like_today(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    _ingest(db_session, b.id, tmp_path, [_extraction("Alice", "Alice is the CEO")],
            "Alice is the CEO.")
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Alice", "Alice is the CTO"), "CONTRADICTS"], "Alice is the CTO.")
    old = _by_text(db_session, b.id, "Alice is the CEO")
    new = _by_text(db_session, b.id, "Alice is the CTO")
    assert old.status == "superseded" and old.superseded_at is not None
    assert old.superseded_by == new.id            # the forward supersede link (today's behavior)
    assert new.status == "active" and new.contradicts == old.id


# ── CONSISTENT never touches the temporal logic ──────────────────────────────────────────────────────
def test_consistent_verdict_coexists_untouched_even_with_dates(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Alice", "Alice likes tea", vf="2018", prec="year")], "Alice likes tea since 2018.")
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Alice", "Alice likes coffee", vf="2020", prec="year"), "CONSISTENT"],
            "Alice likes coffee since 2020.")
    actives = [c for c in _claims(db_session, b.id) if c.status == "active"]
    assert len(actives) == 2                       # both coexist; no supersede
    assert all(c.contradicts is None for c in actives)


# ── THE WIN: disjoint + CONTRADICTS → coexist as time-scoped (both active) ────────────────────────────
def test_disjoint_contradiction_coexists(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Acme", "Bob was CEO", vf="2018", vt="2021", prec="year", etype="org")],
            "Bob was CEO of Acme from 2018 to 2021.")
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Acme", "Alice was CEO", vf="2022", vt="2025", prec="year", etype="org"),
             "CONTRADICTS"], "Alice was CEO of Acme from 2022 to 2025.")
    old = _by_text(db_session, b.id, "Bob was CEO")
    new = _by_text(db_session, b.id, "Alice was CEO")
    assert old.status == "active" and new.status == "active"   # THE WIN — both stay active
    assert old.superseded_by is None and old.superseded_at is None
    assert new.contradicts is None                             # not a supersede


# ── open-ended earlier + later start → coexist + TRUNCATE the earlier's open valid_to ─────────────────
def test_open_ended_earlier_is_truncated(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Acme", "Bob is CEO", vf="2018", prec="year", etype="org")],
            "Bob has been CEO of Acme since 2018.")
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Acme", "Alice is CEO", vf="2022", prec="year", etype="org"), "CONTRADICTS"],
            "Alice has been CEO of Acme since 2022.")
    old = _by_text(db_session, b.id, "Bob is CEO")
    new = _by_text(db_session, b.id, "Alice is CEO")
    assert old.status == "active" and new.status == "active"   # coexist
    assert old.valid_to == _utc(2022)                          # earlier's open end closed to later's start
    assert new.valid_from == _utc(2022) and new.valid_to is None


# ── false-coexist guard #1: same-window overlap → supersede (genuine conflict) ────────────────────────
def test_same_window_overlap_supersedes(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Acme", "Bob is CEO", vf="2020", prec="year", etype="org")],
            "Bob is CEO of Acme since 2020.")
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Acme", "Alice is CEO", vf="2020", prec="year", etype="org"), "CONTRADICTS"],
            "Alice is CEO of Acme since 2020.")
    old = _by_text(db_session, b.id, "Bob is CEO")
    new = _by_text(db_session, b.id, "Alice is CEO")
    assert old.status == "superseded" and old.superseded_by == new.id   # genuine conflict → supersede
    assert new.status == "active"


# ── false-coexist guard #2: one side undated → supersede (can't prove disjointness) ───────────────────
def test_one_side_undated_supersedes(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Acme", "Bob is CEO", etype="org")], "Bob is CEO of Acme.")   # E undated
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Acme", "Alice is CEO", vf="2022", prec="year", etype="org"), "CONTRADICTS"],
            "Alice became CEO of Acme in 2022.")
    old = _by_text(db_session, b.id, "Bob is CEO")
    new = _by_text(db_session, b.id, "Alice is CEO")
    assert old.status == "superseded" and old.superseded_by == new.id
    assert new.status == "active"


# ── event immutability: disjoint point-events coexist and are NEVER truncated ─────────────────────────
def test_disjoint_point_events_coexist_without_truncation(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Dana", "lived in Berlin", vf="2019-05-01", vt="2019-05-01", prec="day")],
            "Dana lived in Berlin on 2019-05-01.")
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Dana", "lived in Paris", vf="2021-03-01", vt="2021-03-01", prec="day"),
             "CONTRADICTS"], "Dana lived in Paris on 2021-03-01.")
    berlin = _by_text(db_session, b.id, "lived in Berlin")
    paris = _by_text(db_session, b.id, "lived in Paris")
    assert berlin.status == "active" and paris.status == "active"
    # bounded events are never open-ended → never truncated: the earlier event keeps its exact end.
    assert berlin.valid_to == _utc(2019, 5, 1)


# ── CROSS-DOMAIN PARITY: identical disjoint→coexist logic, ZERO domain-specific code (overfit guard) ──
@pytest.mark.parametrize("etype,subj,old_text,new_text", [
    ("org", "Acme", "Bob was CEO", "Alice was CEO"),                 # office-holder
    ("person", "Carol", "worked at Globex", "worked at Initech"),    # employment
    ("person", "Dana", "lived in Berlin", "lived in Paris"),         # residence
    ("product", "Widget", "shipped v1", "shipped v2"),               # product-version
    ("plan", "ProPlan", "cost $10/mo", "cost $20/mo"),               # pricing
    ("club", "ChessClub", "member Eve", "member Frank"),             # membership
])
def test_cross_domain_disjoint_coexists_identically(db_session, tmp_path, etype, subj, old_text, new_text):
    b = create_brain(db_session, name="B"); db_session.flush()
    _ingest(db_session, b.id, tmp_path,
            [_extraction(subj, old_text, vf="2018", vt="2021", prec="year", etype=etype)],
            f"{subj}: {old_text} 2018 to 2021.")
    _ingest(db_session, b.id, tmp_path,
            [_extraction(subj, new_text, vf="2022", vt="2025", prec="year", etype=etype), "CONTRADICTS"],
            f"{subj}: {new_text} 2022 to 2025.")
    old = _by_text(db_session, b.id, old_text)
    new = _by_text(db_session, b.id, new_text)
    assert old.status == "active" and new.status == "active"   # same coexist outcome for every domain
    assert old.superseded_by is None


# ── re-ingest idempotency: re-stating the same dated fact (CONSISTENT) doesn't supersede/mangle ───────
def test_reingest_same_dated_fact_is_idempotent_no_supersede(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    doc = _extraction("Acme", "Bob was CEO", vf="2018", vt="2021", prec="year", etype="org")
    _ingest(db_session, b.id, tmp_path, [doc], "Bob was CEO of Acme 2018 to 2021.")
    _ingest(db_session, b.id, tmp_path, [doc, "CONSISTENT"], "Bob was CEO of Acme 2018 to 2021.")
    actives = [c for c in _claims(db_session, b.id) if c.status == "active"]
    assert all(c.status == "active" for c in _claims(db_session, b.id))   # nothing superseded
    assert all(c.valid_from == _utc(2018) and c.valid_to == _utc(2021) for c in actives)
