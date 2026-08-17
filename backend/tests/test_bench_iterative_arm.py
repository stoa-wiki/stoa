"""Tests for the IRCoT-style ITERATIVE / multi-round RAG baseline (stoa/eval/bench/iterative_arm.py).

Two tiers:
* LOOP-LOGIC — the IRCoT loop over a FAKE `retrieve` (monkeypatched module global) + a FakeLLM scripted
  to emit N reasoning steps then an answer marker. Pure/fast, deterministic; proves the round/call
  accounting, the answer-marker stop, the first-seen source unions, and dedupe.
* DB — one end-to-end `iterative_answer` over a tiny 2-doc corpus ingested into a real Postgres (the
  db_session fixture spins pgvector via testcontainers) under FakeLLM. FakeLLM can't measure retrieval
  QUALITY, so this asserts SHAPE/wiring — a populated IterativeResult with real retrieval + a non-empty
  answer.
"""
import json
from types import SimpleNamespace

import stoa.eval.bench.iterative_arm as iterative_arm
from stoa.config import Settings
from stoa.eval.bench.iterative_arm import IterativeResult, iterative_answer
from stoa.eval.corpus import ingest_corpus
from stoa.providers.llm import FakeLLM


# ── loop-logic helpers ────────────────────────────────────────────────────────────────────────────
def _mk_retrieval(seed, ctx, titles, chunks=()):
    """A canned Retrieval-like object: SimpleNamespace with .trace (seed/context source ids + seed
    chunk texts), .citations (source_title carriers), and a .prompt (ignored by the direct-complete
    final-synth path)."""
    trace = SimpleNamespace(seed_source_ids=list(seed), context_source_ids=list(ctx),
                            seed_chunk_texts=[SimpleNamespace(text=t) for t in chunks])
    return SimpleNamespace(trace=trace,
                           citations=[SimpleNamespace(source_title=t) for t in titles],
                           prompt="engine-assembled-prompt")


class _ScriptedRetrieve:
    """A fake `retrieve` that returns a different canned Retrieval per round, and records the query +
    settings it was called with (so tests can prove IRCoT query-threading and the injected settings)."""

    def __init__(self, per_round):
        self._per_round = per_round
        self.queries = []
        self.settings_seen = []

    def __call__(self, *, session, settings, llm, brain_ids, question):
        idx = min(len(self.queries), len(self._per_round) - 1)
        self.queries.append(question)
        self.settings_seen.append(settings)
        return _mk_retrieval(*self._per_round[idx])


def _settings():
    return Settings(_env_file=None)


# ── loop-logic tier ─────────────────────────────────────────────────────────────────────────────
def test_stops_at_answer_marker_multi_round(monkeypatch):
    """The loop stops on the FIRST reasoning step carrying the answer marker: rounds == that step
    (not max_steps); one retrieve + one reasoning complete per round; the answer is extracted; the
    source unions are first-seen across rounds; cited sources are deduped."""
    per_round = [
        (["s1"], ["s1", "s2"], ["Doc1"], ["chunk a"]),
        (["s2"], ["s2", "s3"], ["Doc2", "Doc1"], ["chunk b"]),
        (["s3"], ["s3", "s4"], ["Doc3"], ["chunk c"]),
    ]
    fake = _ScriptedRetrieve(per_round)
    monkeypatch.setattr(iterative_arm, "retrieve", fake)
    llm = FakeLLM(responses=["First I consider the planets.",
                             "Then I narrow to the outermost one.",
                             "So the answer is: Neptune"])

    res = iterative_answer(session=None, settings=_settings(), llm=llm, brain_ids=[],
                           question="Which planet is farthest from the Sun?", max_steps=5)

    assert isinstance(res, IterativeResult)
    assert res.answer == "Neptune"
    assert res.rounds == 3
    assert res.retrieval_calls == 3          # one retrieve per round
    assert res.llm_calls == 3                # one reasoning complete per round; NO final synth (marker fired)
    # IRCoT query-threading: round 1 uses the question; each later round uses the PRIOR reasoning step.
    assert fake.queries == ["Which planet is farthest from the Sun?",
                            "First I consider the planets.",
                            "Then I narrow to the outermost one."]
    assert res.seed_source_ids == ["s1"]                      # round-1 seeds only
    assert res.context_source_ids == ["s1", "s2", "s3", "s4"]  # first-seen union across rounds
    assert res.cited_sources == ["Doc1", "Doc2", "Doc3"]      # deduped union (Doc1 seen twice)
    assert res.output_tokens > 0             # deterministic fallback counts the produced text under FakeLLM


def test_single_round_marker_on_step_1(monkeypatch):
    """A marker on the very first reasoning step → one round, one retrieve, one llm call, no synth."""
    fake = _ScriptedRetrieve([(["s1"], ["s1"], ["Doc1"], ["c1"])])
    monkeypatch.setattr(iterative_arm, "retrieve", fake)
    llm = FakeLLM(responses=["So the answer is: Neptune"])

    res = iterative_answer(session=None, settings=_settings(), llm=llm, brain_ids=[],
                           question="Q?", max_steps=5)

    assert res.answer == "Neptune"
    assert res.rounds == 1
    assert res.retrieval_calls == 1
    assert res.llm_calls == 1


def test_answer_marker_variant_bare_colon(monkeypatch):
    """The bare 'Answer:' marker (no ' is') is also recognized, case-insensitively."""
    fake = _ScriptedRetrieve([(["s1"], ["s1"], ["Doc1"])])
    monkeypatch.setattr(iterative_arm, "retrieve", fake)
    llm = FakeLLM(responses=["Answer: Mars"])

    res = iterative_answer(session=None, settings=_settings(), llm=llm, brain_ids=[],
                           question="Q?", max_steps=5)
    assert res.answer == "Mars"
    assert res.rounds == 1
    assert res.llm_calls == 1


def test_max_steps_cap_runs_final_synth(monkeypatch):
    """When the LLM never emits a marker, the loop is capped at max_steps and ONE final synthesis
    runs: rounds == max_steps, retrieval_calls == max_steps, llm_calls == max_steps + 1, and the
    answer is the final synthesis text."""
    fake = _ScriptedRetrieve([(["s1"], ["s1"], ["Doc1"], ["c1"])])
    monkeypatch.setattr(iterative_arm, "retrieve", fake)
    llm = FakeLLM(responses=["Still reasoning, no conclusion yet."])   # cycles; never a marker

    res = iterative_answer(session=None, settings=_settings(), llm=llm, brain_ids=[],
                           question="Q?", max_steps=3)

    assert res.rounds == 3
    assert res.retrieval_calls == 3
    assert res.llm_calls == 4                 # 3 reasoning steps + 1 final synth
    assert res.answer == "Still reasoning, no conclusion yet."
    assert res.output_tokens > 0


def test_injected_retrieval_settings_are_used(monkeypatch):
    """The injected retrieval_settings are threaded verbatim into every retrieve() call (the plain-
    vector-per-round seam) rather than the engine picking its own."""
    fake = _ScriptedRetrieve([(["s1"], ["s1"], ["Doc1"])])
    monkeypatch.setattr(iterative_arm, "retrieve", fake)
    llm = FakeLLM(responses=["thinking"])   # never a marker → runs to the cap
    injected = _settings()

    iterative_answer(session=None, settings=_settings(), llm=llm, brain_ids=[],
                     question="Q?", max_steps=2, retrieval_settings=injected)

    assert fake.settings_seen and all(s is injected for s in fake.settings_seen)


def test_robust_when_llm_step_raises(monkeypatch):
    """A provider hiccup on an LLM step must NOT sink the loop — each failed step degrades to empty
    (treated as 'no marker'); the run completes to the cap + final synth and returns a result."""
    class _RaisingLLM(FakeLLM):
        def complete(self, prompt):
            raise RuntimeError("provider 500 (simulated)")

    fake = _ScriptedRetrieve([(["s1"], ["s1"], ["Doc1"])])
    monkeypatch.setattr(iterative_arm, "retrieve", fake)
    llm = _RaisingLLM(responses=["x"])

    res = iterative_answer(session=None, settings=_settings(), llm=llm, brain_ids=[],
                           question="Q?", max_steps=2)

    assert isinstance(res, IterativeResult)
    assert res.answer == ""                   # every step failed → empty answer, no exception
    assert res.rounds == 2
    assert res.retrieval_calls == 2
    assert res.llm_calls == 3                 # 2 reasoning + 1 final synth (all raised, all counted)


# ── DB tier ───────────────────────────────────────────────────────────────────────────────────────
def _generic_extraction_json():
    """A generic always-valid extraction payload, reused for EVERY FakeLLM call so ingest never breaks
    and the reasoning steps carry NO answer marker (so the arm runs to the cap + a final synth)."""
    return json.dumps({
        "entities": [{"name": "Company", "type": "org", "summary": "A generic company"}],
        "relationships": [],
        "claims": [{"entity": "Company", "text": "A company exists"}],
    })


def _tiny_corpus(tmp_path):
    d = tmp_path / "corpus"; d.mkdir()
    (d / "acme.md").write_text("Acme is based in Seattle. It builds widgets.")
    (d / "globex.md").write_text("Globex operates in Tokyo. It manufactures gadgets.")
    return d


def test_iterative_answer_end_to_end(db_session, tmp_path):
    """End-to-end over a real ingested 2-doc corpus under FakeLLM: a populated IterativeResult with
    real retrieval (>=1 retrieval call, non-empty source ids) and a non-empty answer. SHAPE only —
    FakeLLM can't measure answer/retrieval QUALITY."""
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    llm = FakeLLM(responses=[_generic_extraction_json()])
    corpus = ingest_corpus(session=db_session, settings=settings, llm=llm,
                           corpus_dir=str(_tiny_corpus(tmp_path)), brain_name="iter-corpus")
    db_session.flush()

    res = iterative_answer(session=db_session, settings=settings, llm=llm,
                           brain_ids=[corpus.brain_id],
                           question="Where do Acme and Globex operate?", max_steps=2)

    assert isinstance(res, IterativeResult)
    assert res.retrieval_calls >= 1
    assert res.rounds >= 1
    assert res.llm_calls >= res.rounds        # at least one reasoning call per round
    assert isinstance(res.answer, str) and res.answer.strip()   # non-empty answer
    assert len(res.seed_source_ids) >= 1      # plain-vector KNN retrieved something
    assert len(res.context_source_ids) >= 1
    assert isinstance(res.cited_sources, list)
    assert res.output_tokens > 0              # deterministic fallback fired (FakeLLM meters nothing)
