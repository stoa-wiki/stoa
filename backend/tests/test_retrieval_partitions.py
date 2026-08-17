"""The partition seam wired into the REAL pipeline.

The partition prototype PROVED the partition INTERFACE (LocalPartition / RetrievalContribution / fuse_contributions)
is byte-identical to today's single-session retrieve() (see test_partition_prototype.py). This file
proves the PRODUCTION INTEGRATION of that interface into retrieve()/answer():

  (a) BYTE-IDENTICAL DEFAULT (the byte-identity invariant) — retrieve(partitions=None) over a multi-brain set is
      identical to routing through ONE explicit LocalPartition over all brain_ids: same citation refs
      (SAME order), same sources, same prompt, same context text, and the SAME plain-named trace
      stages (no "p0:" prefix, no fuse_partitions stage). The full existing retrieval suite passing
      UNCHANGED is the real byte-identical proof; this pins the default==single-partition unification.
  (b) PARTITIONED PATH — retrieve(partitions=[p_a, p_b]) fuses two partitions: the surviving cited
      SOURCE set equals the default, with BOTH brains represented (the prototype's proven equivalence).
  (c) RESILIENCY — a partition that raises OR times out drops to a logged gap; the ask still returns
      the SURVIVING partition's sources, no exception escapes, and the failure is surfaced (a note),
      never silent (for resiliency: a dead partition ≠ a dead ask).
  (d) 1c REQUESTER-SYNTHESIS — answer()'s synthesis provider resolves from an overridable REQUESTER
      seam; default == today's brain_ids[0] scoping (single-user byte-identical), and the seam is
      overridable (a deployment layer resolves the requester's provider — requester-pays).

DB-backed (skips cleanly without Postgres via the db_session fixture).
"""
from __future__ import annotations

import time

import pytest

from stoa.config import Settings
from stoa.providers.llm import FakeLLM, LLMProvider
from stoa.providers.models import Task
from stoa.repository import create_brain
from stoa.retrieval import pipeline
from stoa.retrieval.partitions import LocalPartition, RetrievalContribution
from stoa.retrieval.pipeline import answer, retrieve
# reuse the Task-6 corpus helpers (a two-source + two-node graph brain; a bulk single-source brain)
from tests.test_partition_prototype import _seed_brain

QUESTION = "Which datastore does each platform rely on for its records?"


def _refs(r) -> list[str]:
    return [c.ref for c in r.citations]


def _src_ids(r) -> set[str]:
    return {s.source_id for s in r.sources}


# --- (a) BYTE-IDENTICAL DEFAULT — the byte-identity invariant --------------------------------------------------

def test_default_partitions_none_equals_single_local_partition(db_session):
    """The OSS default (partitions=None) MUST be the SAME code path as ONE LocalPartition over all
    brain_ids: byte-identical citations (same order), sources, prompt, context text, and trace ids.
    This is the unification proof — one path, no divergence."""
    a = _seed_brain(db_session, name="Atlas", prefix="atlas")
    b = _seed_brain(db_session, name="Helios", prefix="helios")
    settings = Settings(_env_file=None)
    llm = FakeLLM(responses=["answer"])

    default = retrieve(session=db_session, settings=settings, llm=llm,
                       brain_ids=[a.id, b.id], question=QUESTION,
                       public_origin="https://stoa.example.com")
    explicit = retrieve(session=db_session, settings=settings, llm=llm,
                        brain_ids=[a.id, b.id], question=QUESTION,
                        public_origin="https://stoa.example.com",
                        partitions=[LocalPartition(db_session, [a.id, b.id], llm, settings)])

    assert _refs(default) == _refs(explicit)               # same refs, SAME order
    assert _src_ids(default) == _src_ids(explicit)
    assert default.prompt == explicit.prompt
    assert default.context.text == explicit.context.text
    assert [s.stoa_url for s in default.sources] == [s.stoa_url for s in explicit.sources]
    assert default.embedder_note == explicit.embedder_note
    assert default.retrieval_note == explicit.retrieval_note


def test_default_trace_stages_are_plain_named_not_partition_prefixed(db_session):
    """The byte-identity stage-naming invariant: the default path's trace stages are the plain today-names
    (vector/fuse/gate/rerank/graph_walk/assemble) — NOT "p0:vector", and NO fuse_partitions stage.
    (Existing suite asserts s.name == "gate" / stages[0].name == "vector"; unification must not
    break those.)"""
    a = _seed_brain(db_session, name="Atlas", prefix="atlas")
    b = _seed_brain(db_session, name="Helios", prefix="helios")
    r = retrieve(session=db_session, settings=Settings(_env_file=None),
                 llm=FakeLLM(responses=["x"]), brain_ids=[a.id, b.id], question=QUESTION)
    names = [s.name for s in r.trace.stages]
    assert names[0] == "vector"
    assert "assemble" in names
    assert any(n == "gate" for n in names)
    assert any(n == "graph_walk" for n in names)
    assert not any(":" in n for n in names), names               # no partition prefix
    assert not any(n == "fuse_partitions" for n in names), names  # no multi-partition marker


def test_default_well_formed_citations_sources_prompt(db_session):
    """Snapshot the byte-identical default shape: real citations, source-keyed provenance with deep-links, a
    non-empty prompt, and a well-formed trace — over a multi-brain set."""
    a = _seed_brain(db_session, name="Atlas", prefix="atlas")
    b = _seed_brain(db_session, name="Helios", prefix="helios")
    r = retrieve(session=db_session, settings=Settings(_env_file=None),
                 llm=FakeLLM(responses=["x"]), brain_ids=[a.id, b.id], question=QUESTION,
                 public_origin="https://stoa.example.com")
    assert r.citations and r.prompt
    assert r.sources and all(s.source_id for s in r.sources)
    assert all(s.stoa_url.startswith("https://stoa.example.com/brains/") for s in r.sources)
    assert r.trace is not None and r.trace.stages


# --- (b) PARTITIONED PATH ---------------------------------------------------------------------------

def test_two_partitions_fuse_equivalent_source_set_both_brains(db_session):
    """retrieve(partitions=[p_a, p_b]) fuses two partitions BY RANK: the surviving cited SOURCE set
    equals the default (partitions=None), with BOTH brains represented (Task-6's proven equivalence,
    now through the real pipeline entry point)."""
    a = _seed_brain(db_session, name="Atlas", prefix="atlas")
    b = _seed_brain(db_session, name="Helios", prefix="helios")
    settings = Settings(_env_file=None)
    llm = FakeLLM(responses=["answer"])

    default = retrieve(session=db_session, settings=settings, llm=llm,
                       brain_ids=[a.id, b.id], question=QUESTION)
    partitioned = retrieve(session=db_session, settings=settings, llm=llm,
                           brain_ids=[a.id, b.id], question=QUESTION,
                           partitions=[LocalPartition(db_session, [a.id], llm, settings),
                                       LocalPartition(db_session, [b.id], llm, settings)])

    assert _src_ids(partitioned) == _src_ids(default)
    assert set(_refs(partitioned)) == set(_refs(default))
    assert {c.brain_id for c in partitioned.citations} == {str(a.id), str(b.id)}
    # multi-partition trace stages ARE prefixed + carry the fuse marker (transparency for the seam).
    names = [s.name for s in partitioned.trace.stages]
    assert any(n.startswith("p0:") for n in names) and any(n.startswith("p1:") for n in names)
    assert "fuse_partitions" in names


# --- (c) RESILIENCY — a dead partition ≠ a dead ask -------------------------------------------------

class _RaisingPartition:
    """A partition whose retrieve() blows up (a remote MCP partition down / a tenant DB unreachable)."""
    def retrieve(self, question, *, candidate_k=None):  # noqa: ANN001, ARG002
        raise RuntimeError("partition backend unreachable")


class _SleepingPartition:
    """A partition that hangs past the per-partition timeout (a slow/wedged remote partition)."""
    def __init__(self, seconds: float):
        self._seconds = seconds
    def retrieve(self, question, *, candidate_k=None):  # noqa: ANN001, ARG002
        time.sleep(self._seconds)
        return RetrievalContribution()


def test_raising_partition_drops_to_gap_survivor_answers(db_session):
    """A partition that RAISES is dropped to a logged gap; the ask still returns the SURVIVING
    partition's sources, no exception escapes, and the failure is surfaced (not silent)."""
    a = _seed_brain(db_session, name="Atlas", prefix="atlas")
    settings = Settings(_env_file=None)
    llm = FakeLLM(responses=["x"])
    good = LocalPartition(db_session, [a.id], llm, settings)

    r = retrieve(session=db_session, settings=settings, llm=llm,
                 brain_ids=[a.id], question=QUESTION,
                 partitions=[good, _RaisingPartition()])

    assert r.sources, "the surviving partition's sources must still be present"
    assert {c.brain_id for c in r.citations} == {str(a.id)}
    assert "unavailable" in r.retrieval_note.lower()  # surfaced, never silent


def test_timed_out_partition_drops_to_gap_survivor_answers(db_session, monkeypatch):
    """A partition that HANGS past the per-partition timeout is dropped to a gap; the survivor's
    sources still return. Timeout is shortened via the module knob so the test is fast."""
    monkeypatch.setattr(pipeline, "PARTITION_TIMEOUT_S", 0.2)
    a = _seed_brain(db_session, name="Atlas", prefix="atlas")
    settings = Settings(_env_file=None)
    llm = FakeLLM(responses=["x"])
    good = LocalPartition(db_session, [a.id], llm, settings)

    r = retrieve(session=db_session, settings=settings, llm=llm,
                 brain_ids=[a.id], question=QUESTION,
                 partitions=[good, _SleepingPartition(5.0)])

    assert r.sources, "the survivor's sources must still be present despite the hung partition"
    assert {c.brain_id for c in r.citations} == {str(a.id)}
    assert "timed out" in r.retrieval_note.lower() or "unavailable" in r.retrieval_note.lower()


def test_all_partitions_fail_returns_empty_but_well_formed(db_session):
    """Even when EVERY partition dies, no exception escapes — the ask returns an empty-but-well-formed
    Retrieval (no sources/citations, a surfaced note), never a crash."""
    settings = Settings(_env_file=None)
    llm = FakeLLM(responses=["x"])
    r = retrieve(session=db_session, settings=settings, llm=llm,
                 brain_ids=[], question=QUESTION,
                 partitions=[_RaisingPartition(), _RaisingPartition()])
    assert r.citations == [] and r.sources == []
    assert r.prompt  # a well-formed (no-context) prompt is still built
    assert "unavailable" in r.retrieval_note.lower()


# --- (d) 1c REQUESTER-SYNTHESIS ---------------------------------------------------------------------

class _RecordingLLM(LLMProvider):
    """Records which CHAT model its stream() ran under (mirrors test_retrieval_chat_override)."""
    def __init__(self, calls, models=None, task=Task.CHAT, embed_model=None):
        self.calls = calls
        self._models = models or {}
        self._task = task
        self._embed_model = embed_model
    def with_task_overrides(self, overrides):
        return _RecordingLLM(self.calls, {**self._models, **overrides}, self._task, self._embed_model)
    def for_task(self, task):
        return _RecordingLLM(self.calls, self._models, task, self._embed_model)
    def for_embedder(self, m):
        return _RecordingLLM(self.calls, self._models, self._task, m)
    def stream(self, p):
        self.calls.append(("stream", self._models.get(Task.CHAT, "base-chat")))
        yield "answer"
    def complete(self, p):
        return "answer"
    def embed(self, t):
        return [0.0] * 8
    @property
    def inference_model_id(self):
        return self._models.get(self._task, "base")
    @property
    def embedding_model_id(self):
        return self._embed_model or "embed"


def test_requester_synthesis_default_is_brain_primary_scoping(db_session):
    """DEFAULT (no resolver installed): answer() scopes synthesis to brain_ids[0]'s chat override —
    byte-identical to today's _chat_scoped_llm behavior (single-user)."""
    brain = create_brain(db_session, name="b", embed_model_id="fake-embedding", embed_dim=None)
    brain.task_model_overrides = {"chat": "openai/gpt-5.5"}
    db_session.flush()
    calls: list = []
    answer(session=db_session, settings=Settings(_env_file=None),
           llm=_RecordingLLM(calls), brain_ids=[brain.id], question="hi")
    stream_calls = [c for c in calls if c[0] == "stream"]
    assert stream_calls and stream_calls[0][1] == "openai/gpt-5.5"


def test_requester_synthesis_seam_is_overridable(db_session):
    """The 1c seam: an installed resolver decides WHOSE provider synthesizes (requester-pays
    / free-collaborator owner-pays exception). Here it forces a marker model,
    proving answer() routes synthesis through the seam, then we clear it (byte-identical default)."""
    brain = create_brain(db_session, name="b", embed_model_id="fake-embedding", embed_dim=None)
    db_session.flush()
    calls: list = []
    recording = _RecordingLLM(calls)

    def resolver(session, llm, brain_ids, chat_model=None):
        # the resolver ignores brain_ids[0] scoping and returns the REQUESTER's provider (marker).
        return llm.with_task_overrides({Task.CHAT: "requester/override-model"})

    pipeline.set_synthesis_llm_resolver(resolver)
    try:
        answer(session=db_session, settings=Settings(_env_file=None),
               llm=recording, brain_ids=[brain.id], question="hi")
    finally:
        pipeline.set_synthesis_llm_resolver(None)  # never leak the resolver hook across tests
    stream_calls = [c for c in calls if c[0] == "stream"]
    assert stream_calls and stream_calls[0][1] == "requester/override-model"

    # cleared → back to the default (base chat), proving None restores byte-identical behavior.
    calls2: list = []
    answer(session=db_session, settings=Settings(_env_file=None),
           llm=_RecordingLLM(calls2), brain_ids=[brain.id], question="hi")
    assert [c for c in calls2 if c[0] == "stream"][0][1] == "base-chat"
