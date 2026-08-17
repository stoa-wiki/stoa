"""Provenance layer over a real retrieval: sources[] (deep-links), trace gating, gap-note.

Uses a real DB + a fake embedder so a chunk actually retrieves; the pipeline builds sources from the
surviving citations. These prove the SHAPE + the security invariants (URL is server-built, IDs-only,
answer stays sanitized-free-text) at the pipeline boundary; the tool-surface + REST tests layer on top.
"""
from __future__ import annotations

import uuid

import pytest

from stoa.config import Settings
from stoa.models import Brain, Chunk, Source, Node, Claim
from stoa.providers.llm import FakeLLM
from stoa.retrieval.pipeline import answer, retrieve
from stoa.retrieval.provenance import build_sources, gap_note_for
from stoa.retrieval.schemas import Citation


def _seed_brain_with_chunk(session, *, embed_dim=8):
    """A brain with one source + one embedded chunk, so vector_search returns a real seed."""
    b = Brain(name="prov", embed_model_id="fake/embed", embed_dim=embed_dim)
    session.add(b); session.flush()
    src = Source(brain_id=b.id, title="Q3 report", storage_uri="mem://q3", status="ingested")
    session.add(src); session.flush()
    vec = [0.1] * embed_dim
    ch = Chunk(brain_id=b.id, source_id=src.id, text="Revenue grew 40 percent in Q3.",
               ordinal=2, embedding=vec)
    session.add(ch); session.flush()
    return b, src, ch


def _fake_llm(embed_dim=8):
    # FakeLLM returns a deterministic embedding + a canned completion; align embed dim to the chunk.
    return FakeLLM(responses=["Revenue grew 40% [1]."], embed_dim=embed_dim)


def test_retrieve_builds_sources_with_deeplinks(db_session):
    b, src, ch = _seed_brain_with_chunk(db_session)
    r = retrieve(session=db_session, settings=Settings(llm_provider="fake"),
                 llm=_fake_llm(), brain_ids=[b.id], question="revenue",
                 public_origin="https://stoa.example.com")
    assert r.sources, "expected at least one source-keyed provenance entry"
    s = r.sources[0]
    assert s.source_id == str(src.id)
    assert s.source_title == "Q3 report"
    assert s.brain_id == str(b.id)
    # The stoa_url is SERVER-BUILT from ids only: exact host + the allowlisted template + passage.
    assert s.stoa_url == f"https://stoa.example.com/brains/{b.id}/sources/{src.id}#passage-2"
    assert s.n == [1]  # backs citation [1]


def test_retrieve_no_origin_omits_urls_but_keeps_sources(db_session):
    b, src, ch = _seed_brain_with_chunk(db_session)
    r = retrieve(session=db_session, settings=Settings(llm_provider="fake"),
                 llm=_fake_llm(), brain_ids=[b.id], question="revenue", public_origin="")
    assert r.sources and r.sources[0].source_id == str(src.id)
    assert r.sources[0].stoa_url == ""  # no origin → no link, but the structured source remains


def test_answer_trace_gated_off_by_default(db_session):
    b, src, ch = _seed_brain_with_chunk(db_session)
    a = answer(session=db_session, settings=Settings(llm_provider="fake"), llm=_fake_llm(),
               brain_ids=[b.id], question="revenue")
    assert a.trace is None  # hot path: no trace unless requested


def test_answer_trace_view_when_requested_excludes_chunk_text(db_session):
    b, src, ch = _seed_brain_with_chunk(db_session)
    a = answer(session=db_session, settings=Settings(llm_provider="fake"), llm=_fake_llm(),
               brain_ids=[b.id], question="revenue", include_trace=True)
    assert a.trace is not None
    assert a.trace.stages, "trace should carry the ordered pipeline stages"
    assert str(src.id) in a.trace.context_source_ids
    # The safe trace view must NOT expose raw chunk texts (they're eval-only on the internal trace).
    assert not hasattr(a.trace, "seed_chunk_texts")


def test_answer_sources_present_via_answer(db_session):
    b, src, ch = _seed_brain_with_chunk(db_session)
    a = answer(session=db_session, settings=Settings(llm_provider="fake"), llm=_fake_llm(),
               brain_ids=[b.id], question="revenue", public_origin="https://stoa.example.com")
    assert a.sources and a.sources[0].stoa_url.startswith("https://stoa.example.com/brains/")


# --- gap-note ---------------------------------------------------------------------------------------

def test_gap_note_thin_single_source(db_session):
    b, src, ch = _seed_brain_with_chunk(db_session)
    r = retrieve(session=db_session, settings=Settings(llm_provider="fake"),
                 llm=_fake_llm(), brain_ids=[b.id], question="revenue")
    note = gap_note_for(db_session, [b.id], r.sources)
    assert "single source" in note.lower()


def test_gap_note_conflict_takes_precedence(db_session):
    b, src, ch = _seed_brain_with_chunk(db_session)
    # A node + two claims where one contradicts the other, both evidenced by the cited source.
    n = Node(brain_id=b.id, name="Revenue"); db_session.add(n); db_session.flush()
    c1 = Claim(brain_id=b.id, node_id=n.id, text="Revenue grew 40%.", status="active",
               source_id=src.id)
    db_session.add(c1); db_session.flush()
    c2 = Claim(brain_id=b.id, node_id=n.id, text="Revenue grew 50%.", status="active",
               source_id=src.id, contradicts=c1.id)
    db_session.add(c2); db_session.flush()
    r = retrieve(session=db_session, settings=Settings(llm_provider="fake"),
                 llm=_fake_llm(), brain_ids=[b.id], question="revenue")
    note = gap_note_for(db_session, [b.id], r.sources)
    assert "conflicting" in note.lower() or "superseded" in note.lower()


def test_gap_note_empty_when_no_sources(db_session):
    b = Brain(name="empty"); db_session.add(b); db_session.flush()
    assert gap_note_for(db_session, [b.id], []) == ""


def test_gap_note_multi_source_no_thin(db_session):
    # Two distinct cited sources, no contradiction → no note (we only flag confident signals).
    b, src, ch = _seed_brain_with_chunk(db_session)
    src2 = Source(brain_id=b.id, title="Q4 report", storage_uri="mem://q4", status="ingested")
    db_session.add(src2); db_session.flush()
    sources = build_sources(db_session, [
        Citation(n=1, source_title="Q3 report", brain_id=str(b.id), ref=f"chunk:{ch.id}"),
    ])
    # Fabricate a second source-keyed entry so len(distinct)==2 (the retrieval only returned one
    # chunk here; this asserts the multi-source branch of gap_note_for directly).
    from stoa.retrieval.schemas import AnswerSource
    sources.append(AnswerSource(n=[2], source_id=str(src2.id), source_title="Q4 report",
                                brain_id=str(b.id)))
    assert gap_note_for(db_session, [b.id], sources) == ""
