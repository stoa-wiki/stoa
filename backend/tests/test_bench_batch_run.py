"""Tests for the RESUMABLE batched benchmark runner (``stoa.eval.bench.batch_run``).

Three tiers, mirroring the discipline in test_bench_runner.py:

* PURE — checkpoint + BenchRow<->JSONL round-trips, pending/scored bookkeeping, the pure phase-3
  gated/ungated report and its rendering. No DB, no LLM. Fast, deterministic.
* DB-backed (FakeLLM + testcontainers pg17, via a local ``batch_factory`` sessionmaker fixture that
  mirrors conftest's ``db_session``): phase-1 durable/idempotent/resumable/paced/retrying ingest into a
  COMMITTED brain; phase-2 resumable per-(query, arm) scoring into JSONL (shape + resume + error rows);
  the end-to-end phase-1->2->3 shape. FakeLLM can't measure retrieval QUALITY, so these assert SHAPE.
* LIVE (RUN_EVAL-gated, mirrors test_bench_runner_bedrock.py): phase-1->2->3 over a tiny 2-doc corpus on
  a REAL provider completes with finite stoa-arm metrics. Skipped unless RUN_EVAL=1.
"""
import json
import math
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

import stoa.eval.bench.batch_run as br
from stoa.config import Settings
from stoa.db import session_scope
from stoa.eval.bench.report import BenchRow
from stoa.eval.fixtures import EvalQuery, EvalSet
from stoa.models import Base, Source
from stoa.providers.errors import ProviderUnavailableError
from stoa.providers.llm import FakeLLM


# -- local fixtures / helpers ------------------------------------------------------------------------
@pytest.fixture()
def batch_factory(pg_url):
    """A sessionmaker over a freshly-migrated pgvector DB - mirrors conftest's ``db_session`` but
    yields the FACTORY (batch_run opens its OWN per-unit ``session_scope`` from it, committing each
    doc / (query, arm) independently). Skips when no database is reachable (pg_url handles the skip)."""
    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    yield factory
    engine.dispose()


def _noop_sleep(_seconds):
    """A no-op _sleep injection so DB tests never incur real pacing/backoff delays."""
    return None


def _generic_extraction_json():
    """A generic, always-valid extraction payload reused for EVERY FakeLLM call (cycled), so ingest
    can never break on a mis-cycled response, and the JSON that FakeLLM also returns as the 'answer'
    never accidentally 'hits' an expected answer point (keeps the honesty gate deterministic)."""
    return json.dumps({
        "entities": [{"name": "Company", "type": "org", "summary": "A generic company"}],
        "relationships": [],
        "claims": [{"entity": "Company", "text": "A company exists"}],
    })


def _fake_llm():
    return FakeLLM(responses=[_generic_extraction_json()])


def _settings(tmp_path):
    return Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))


def _batch_corpus(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "acme.md").write_text("Acme is based in Seattle. It builds widgets.")
    (corpus / "globex.md").write_text("Globex operates in Tokyo. It manufactures gadgets.")
    return corpus


def _batch_eval_set():
    """One query per bucket: multi_hop (mh-), control (ctrl-), unanswerable (noans-). The
    expected_answer_points are tokens ABSENT from the generic FakeLLM answer so no gated query is
    spuriously judged 'solved' by the naive arm."""
    return EvalSet(seed_k=8, queries=[
        EvalQuery(id="mh-1", question="Where do Acme and Globex operate?", content_type="narrative",
                  relevant_source_ids=["acme.md", "globex.md"],
                  expected_answer_points=["Seattle", "Tokyo"], multi_hop=True, must_cite=True),
        EvalQuery(id="ctrl-1", question="What does Acme build?", content_type="narrative",
                  relevant_source_ids=["acme.md"], expected_answer_points=["widgets"], must_cite=True),
        EvalQuery(id="noans-1", question="What is Acme's stock price?", content_type="narrative",
                  relevant_source_ids=[], no_answer_expected=True, must_cite=False),
    ])


def _run_phase1(batch_factory, tmp_path, **over):
    """Ingest the standard 2-doc corpus into a persistent brain; return (ckpt, settings, cp_path)."""
    corpus = _batch_corpus(tmp_path)
    cp = str(tmp_path / "ingest_checkpoint.json")
    settings = _settings(tmp_path)
    ckpt = br.phase1_ingest(factory=batch_factory, settings=settings, llm=_fake_llm(),
                            corpus_dir=str(corpus), checkpoint_path=cp, _sleep=_noop_sleep, **over)
    return ckpt, settings, cp


def _brain_source_titles(factory, brain_id):
    with session_scope(factory) as s:
        return {t for (t,) in s.query(Source.title).filter_by(brain_id=uuid.UUID(brain_id)).all()}


# -- PURE: checkpoint round-trip ---------------------------------------------------------------------
def test_checkpoint_roundtrip_and_missing_is_fresh(tmp_path):
    ckpt = br.IngestCheckpoint(
        brain_id="11111111-1111-1111-1111-111111111111", brain_name="bench-corpus-persist",
        corpus_dir="eval/bench_corpus", source_id_by_label={"acme.md": "a-id", "globex.md": "g-id"},
        ingested=["acme.md", "globex.md"], skipped=[{"file": "bad.md", "reason": "fatal"}])
    back = br.IngestCheckpoint.from_dict(ckpt.to_dict())
    assert back == ckpt

    path = str(tmp_path / "ingest_checkpoint.json")
    assert br.load_checkpoint(path) == br.IngestCheckpoint()   # missing -> fresh empty
    br.save_checkpoint(path, ckpt)
    assert br.load_checkpoint(path) == ckpt


def test_save_checkpoint_is_atomic_overwrite(tmp_path):
    path = str(tmp_path / "ingest_checkpoint.json")
    br.save_checkpoint(path, br.IngestCheckpoint(brain_id="one", ingested=["a.md"]))
    br.save_checkpoint(path, br.IngestCheckpoint(brain_id="two", ingested=["a.md", "b.md"]))
    reloaded = br.load_checkpoint(path)
    assert reloaded.brain_id == "two" and reloaded.ingested == ["a.md", "b.md"]
    # atomic: no leftover .tmp sidecar
    assert not (tmp_path / "ingest_checkpoint.json.tmp").exists()


# -- PURE: BenchRow <-> JSONL round-trip -------------------------------------------------------------
def test_benchrow_jsonl_roundtrip_preserves_nan_and_values(tmp_path):
    """A closed_book row (NaN retrieval metrics), a finite naive row, and an error row all survive an
    append->load round-trip: NaN float-metric fields come back NaN, and finite/bool/int/str fields are
    exactly preserved."""
    closed = BenchRow(query_id="mh-1", bucket="multi_hop", arm="closed_book",
                      output_tokens=12.0, llm_calls=1.0, wall_ms=5.0, crag=0)   # retrieval metrics NaN
    naive = BenchRow(query_id="ctrl-1", bucket="control", arm="naive", answer_hit=True, declined=False,
                     crag=1, answer_point_f1=0.5, all_recall=0.75, passage_recall=0.5, ndcg=0.9,
                     mrr=1.0, citation_precision=0.4, citation_coverage=0.6, wall_ms=7.0,
                     output_tokens=20.0, llm_calls=2.0, primary_gold_source="acme.md")
    errored = BenchRow(query_id="temp-1", bucket="temporal", arm="stoa", no_answer_expected=True,
                       error="RuntimeError('boom')")

    jsonl = str(tmp_path / "rows.jsonl")
    for row in (closed, naive, errored):
        br.append_row(jsonl, row)
    loaded = br.load_rows(jsonl)
    assert len(loaded) == 3
    lc, ln, le = loaded

    # (a) closed_book: retrieval metrics round-trip as NaN; the finite/int fields are preserved.
    for fld in ("all_recall", "passage_recall", "ndcg", "mrr", "citation_precision",
                "citation_coverage", "answer_point_f1"):
        assert math.isnan(getattr(lc, fld)), fld
    assert lc.output_tokens == 12.0 and lc.llm_calls == 1.0 and lc.wall_ms == 5.0
    assert lc.crag == 0 and isinstance(lc.crag, int)
    assert lc.query_id == "mh-1" and lc.arm == "closed_book" and lc.bucket == "multi_hop"

    # (b) finite naive row: every value preserved exactly, types intact.
    assert ln.answer_hit is True and ln.declined is False and ln.crag == 1
    assert ln.all_recall == 0.75 and ln.answer_point_f1 == 0.5 and ln.ndcg == 0.9
    assert ln.citation_precision == 0.4 and ln.citation_coverage == 0.6
    assert ln.primary_gold_source == "acme.md" and ln.error == ""

    # (c) error row: the error string + bool are preserved; NaN metric fields stay NaN.
    assert le.error == "RuntimeError('boom')" and le.no_answer_expected is True
    assert math.isnan(le.all_recall) and math.isnan(le.answer_point_f1)


def test_load_rows_missing_is_empty(tmp_path):
    assert br.load_rows(str(tmp_path / "nope.jsonl")) == []
    assert br.load_rows_by_arm(str(tmp_path / "nope.jsonl")) == {}
    assert br.scored_pairs(str(tmp_path / "nope.jsonl")) == set()


# -- PURE: scored_pairs / pending_pairs --------------------------------------------------------------
def test_scored_pairs_from_mixed_jsonl(tmp_path):
    jsonl = str(tmp_path / "rows.jsonl")
    for qid, arm in [("mh-1", "closed_book"), ("mh-1", "naive"), ("ctrl-1", "stoa")]:
        br.append_row(jsonl, BenchRow(query_id=qid, bucket="x", arm=arm))
    assert br.scored_pairs(jsonl) == {("mh-1", "closed_book"), ("mh-1", "naive"), ("ctrl-1", "stoa")}


def test_pending_pairs_skips_done_and_preserves_order():
    es = EvalSet(seed_k=8, queries=[
        EvalQuery(id="mh-1", question="q1", content_type="narrative"),
        EvalQuery(id="ctrl-1", question="q2", content_type="narrative"),
    ])
    done = {("mh-1", "closed_book")}
    pending = br.pending_pairs(es, done)
    ids = [(q.id, arm) for q, arm in pending]
    assert ids == [
        ("mh-1", "naive"), ("mh-1", "stoa"),
        ("ctrl-1", "closed_book"), ("ctrl-1", "naive"), ("ctrl-1", "stoa"),
    ]


# -- PURE: phase3_report gated/ungated + render ------------------------------------------------------
def _write_synthetic_rows(jsonl):
    """Two multi_hop queries per arm: mh-1 is naive-SOLVED (full recall + answer hit -> too easy),
    mh-2 is not. The gate should drop mh-1 from the gated report but the ungated report keeps both."""
    rows = []
    for arm in ("closed_book", "naive", "stoa"):
        solved = arm == "naive"     # only the naive arm's mh-1 metrics decide the gate
        rows.append(BenchRow(query_id="mh-1", bucket="multi_hop", arm=arm,
                             all_recall=1.0 if arm != "closed_book" else float("nan"),
                             answer_hit=solved, answer_point_f1=1.0 if solved else 0.2,
                             crag=1 if solved else 0, primary_gold_source="acme.md"))
        rows.append(BenchRow(query_id="mh-2", bucket="multi_hop", arm=arm,
                             all_recall=0.5 if arm != "closed_book" else float("nan"),
                             answer_hit=False, answer_point_f1=0.2, crag=0,
                             primary_gold_source="globex.md"))
    for r in rows:
        br.append_row(jsonl, r)


def test_phase3_report_gates_too_easy_but_ungated_keeps_all(tmp_path):
    jsonl = str(tmp_path / "rows.jsonl")
    _write_synthetic_rows(jsonl)
    result = br.phase3_report(jsonl)
    assert isinstance(result, br.BatchReportResult)

    # gate drops the naive-solved mh-1, keeps mh-2.
    assert result.gate.excluded_ids == ["mh-1"]
    assert result.gate.kept_ids == ["mh-2"]

    # gated report has only mh-2 in multi_hop (n=1 per arm); ungated has both (n=2).
    for arm in ("closed_book", "naive", "stoa"):
        assert result.gated_report.arms[arm].buckets["multi_hop"]["n"] == 1
        assert result.ungated_report.arms[arm].buckets["multi_hop"]["n"] == 2
    assert result.n_rows == 6
    assert set(result.rows_by_arm) == {"closed_book", "naive", "stoa"}


def test_render_batch_report_carries_both_sections_and_gate_summary(tmp_path):
    jsonl = str(tmp_path / "rows.jsonl")
    _write_synthetic_rows(jsonl)
    out = br.render_batch_report(br.phase3_report(jsonl))
    assert "GATED" in out and "UNGATED" in out
    assert "Honest benchmark" in out                 # render_bench_markdown title (both sections)
    assert "kept" in out and "excluded" in out        # gate summary counts
    assert "pass_rate_by_bucket" in out
    assert "multi_hop" in out                          # per-bucket row-count line


# -- DB-backed: phase1_ingest ------------------------------------------------------------------------
def test_phase1_ingests_all_docs_committed_and_idempotent(batch_factory, tmp_path):
    ckpt, _settings_, cp = _run_phase1(batch_factory, tmp_path)

    # committed + visible from a SEPARATE session opened off the same factory.
    assert ckpt.brain_id
    titles = _brain_source_titles(batch_factory, ckpt.brain_id)
    assert titles == {"acme.md", "globex.md"}
    assert set(ckpt.source_id_by_label) == {"acme.md", "globex.md"}
    # checkpoint persisted to disk with the full map.
    assert br.load_checkpoint(cp).source_id_by_label == ckpt.source_id_by_label

    # re-run is a no-op: Source count unchanged, no duplicate.
    br.phase1_ingest(factory=batch_factory, settings=_settings(tmp_path), llm=_fake_llm(),
                     corpus_dir=str(tmp_path / "corpus"), checkpoint_path=cp, _sleep=_noop_sleep)
    with session_scope(batch_factory) as s:
        assert s.query(Source).filter_by(brain_id=uuid.UUID(ckpt.brain_id)).count() == 2


def test_phase1_resume_via_max_docs(batch_factory, tmp_path):
    ckpt, settings, cp = _run_phase1(batch_factory, tmp_path, max_docs=1)
    with session_scope(batch_factory) as s:
        assert s.query(Source).filter_by(brain_id=uuid.UUID(ckpt.brain_id)).count() == 1

    # resume unbounded -> the rest ingest; the brain is reused (same id), final count == corpus size.
    ckpt2 = br.phase1_ingest(factory=batch_factory, settings=_settings(tmp_path), llm=_fake_llm(),
                             corpus_dir=str(tmp_path / "corpus"), checkpoint_path=cp,
                             _sleep=_noop_sleep)
    assert ckpt2.brain_id == ckpt.brain_id
    assert _brain_source_titles(batch_factory, ckpt2.brain_id) == {"acme.md", "globex.md"}


def test_phase1_paces_between_docs(batch_factory, tmp_path):
    calls = []
    br.phase1_ingest(factory=batch_factory, settings=_settings(tmp_path), llm=_fake_llm(),
                     corpus_dir=str(_batch_corpus(tmp_path)),
                     checkpoint_path=str(tmp_path / "cp.json"),
                     _sleep=lambda s: calls.append(s))
    assert calls   # _sleep(pace_s) fired at least once (per-doc pacing hook)


def test_phase1_retries_recoverable_doc(batch_factory, tmp_path, monkeypatch):
    """A doc whose ingest raises a RECOVERABLE error once is retried (fresh session_scope) and still
    lands committed - never silently skipped."""
    real_ingest = br.ingest
    state = {"n": 0}

    def flaky_ingest(**kw):
        state["n"] += 1
        if state["n"] == 1:                       # fail the very first ingest attempt
            raise ProviderUnavailableError("simulated throttle")
        return real_ingest(**kw)

    monkeypatch.setattr(br, "ingest", flaky_ingest)
    ckpt = br.phase1_ingest(factory=batch_factory, settings=_settings(tmp_path), llm=_fake_llm(),
                            corpus_dir=str(_batch_corpus(tmp_path)),
                            checkpoint_path=str(tmp_path / "cp.json"), _sleep=_noop_sleep)
    assert state["n"] >= 3                         # 1 failed + 1 retry (doc1) + 1 (doc2)
    assert _brain_source_titles(batch_factory, ckpt.brain_id) == {"acme.md", "globex.md"}
    assert ckpt.skipped == []                      # retried, not skipped


# -- DB-backed: phase2_score -------------------------------------------------------------------------
def test_phase2_scores_all_pairs_and_is_idempotent(batch_factory, tmp_path):
    ckpt, settings, _cp = _run_phase1(batch_factory, tmp_path)
    jsonl = str(tmp_path / "rows.jsonl")
    es = _batch_eval_set()
    n_q = len(es.queries)
    br.phase2_score(factory=batch_factory, settings=settings, llm=_fake_llm(), eval_set=es,
                    checkpoint=ckpt, jsonl_path=jsonl, _sleep=_noop_sleep)

    rows_by_arm = br.load_rows_by_arm(jsonl)
    for arm in ("closed_book", "naive", "stoa"):
        assert len(rows_by_arm[arm]) == n_q
        assert all(not r.error for r in rows_by_arm[arm]), \
            [r.error for r in rows_by_arm[arm] if r.error]

    # closed_book has no retrieval -> NaN all_recall; the retrieval arms score answerable queries finite.
    assert all(math.isnan(r.all_recall) for r in rows_by_arm["closed_book"])
    for arm in ("naive", "stoa"):
        answerable = [r for r in rows_by_arm[arm] if not r.no_answer_expected]
        assert answerable and all(not math.isnan(r.all_recall) for r in answerable)

    # idempotent: re-run adds no duplicate pair.
    before = br.scored_pairs(jsonl)
    br.phase2_score(factory=batch_factory, settings=settings, llm=_fake_llm(), eval_set=es,
                    checkpoint=ckpt, jsonl_path=jsonl, _sleep=_noop_sleep)
    assert br.scored_pairs(jsonl) == before
    assert len(br.load_rows(jsonl)) == n_q * 3


def test_phase2_resume_via_max_pairs(batch_factory, tmp_path):
    ckpt, settings, _cp = _run_phase1(batch_factory, tmp_path)
    jsonl = str(tmp_path / "rows.jsonl")
    es = _batch_eval_set()
    n_q = len(es.queries)

    br.phase2_score(factory=batch_factory, settings=settings, llm=_fake_llm(), eval_set=es,
                    checkpoint=ckpt, jsonl_path=jsonl, max_pairs=2, _sleep=_noop_sleep)
    assert len(br.scored_pairs(jsonl)) == 2

    br.phase2_score(factory=batch_factory, settings=settings, llm=_fake_llm(), eval_set=es,
                    checkpoint=ckpt, jsonl_path=jsonl, _sleep=_noop_sleep)
    # every (query, arm) pair present exactly once (no dupes).
    assert len(br.scored_pairs(jsonl)) == n_q * 3
    assert len(br.load_rows(jsonl)) == n_q * 3


def test_phase2_writes_error_row_after_exhausted_retries(batch_factory, tmp_path, monkeypatch):
    """A (query, arm) whose scoring keeps raising a recoverable error is written as an error row after
    the retry cap - marking the pair DONE so a re-run never loops on it forever."""
    ckpt, settings, _cp = _run_phase1(batch_factory, tmp_path)
    jsonl = str(tmp_path / "rows.jsonl")
    es = _batch_eval_set()
    n_q = len(es.queries)

    def always_throttle(**kw):
        raise ProviderUnavailableError("simulated throttle")

    monkeypatch.setattr(br, "_score_bench_query", always_throttle)
    br.phase2_score(factory=batch_factory, settings=settings, llm=_fake_llm(), eval_set=es,
                    checkpoint=ckpt, jsonl_path=jsonl, _sleep=_noop_sleep)

    rows = br.load_rows(jsonl)
    assert len(rows) == n_q * 3                     # every pair recorded exactly once (as an error)
    assert all(r.error for r in rows)
    # the pairs are marked done - a second pass adds nothing (no infinite retry).
    br.phase2_score(factory=batch_factory, settings=settings, llm=_fake_llm(), eval_set=es,
                    checkpoint=ckpt, jsonl_path=jsonl, _sleep=_noop_sleep)
    assert len(br.load_rows(jsonl)) == n_q * 3


def test_end_to_end_phase1_phase2_phase3(batch_factory, tmp_path):
    ckpt, settings, _cp = _run_phase1(batch_factory, tmp_path)
    jsonl = str(tmp_path / "rows.jsonl")
    es = _batch_eval_set()
    br.phase2_score(factory=batch_factory, settings=settings, llm=_fake_llm(), eval_set=es,
                    checkpoint=ckpt, jsonl_path=jsonl, _sleep=_noop_sleep)
    result = br.phase3_report(jsonl)
    assert isinstance(result, br.BatchReportResult)

    out = br.render_batch_report(result)
    assert "GATED" in out and "UNGATED" in out
    assert set(result.ungated_report.arms) == {"closed_book", "naive", "stoa"}
    # nothing is too easy under FakeLLM -> all three queries kept, none excluded.
    assert set(result.gate.kept_ids) == {"mh-1", "ctrl-1", "noans-1"}
    assert result.gate.excluded_ids == []


# -- LIVE (RUN_EVAL-gated real provider) -------------------------------------------------------------
def test_batch_run_bedrock_smoke(require_eval, batch_factory, tmp_path):
    """phase1->2->3 over a tiny 2-doc corpus on a REAL provider completes with finite stoa-arm metrics.
    Skipped unless RUN_EVAL=1; e.g.:

        RUN_EVAL=1 STOA_LLM_PROVIDER=bedrock AWS_REGION=us-west-2 \
        uv run pytest tests/test_bench_batch_run.py -q -s -k bedrock
    """
    import os

    from stoa.providers.llm import get_llm

    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"),
                        llm_provider=os.environ.get("STOA_LLM_PROVIDER", "bedrock"),
                        aws_region=os.environ.get("AWS_REGION", "us-west-2"),
                        model_structured_mode="function", contextual_retrieval=False)
    llm = get_llm(settings)

    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "acme.md").write_text("Acme Corp is headquartered in Seattle. Acme builds widgets.")
    (corpus / "globex.md").write_text("Globex operates out of Tokyo and manufactures gadgets.")
    es = EvalSet(seed_k=8, queries=[
        EvalQuery(id="mh-1", question="Where is Acme based and what does it build?",
                  content_type="narrative", relevant_source_ids=["acme.md"],
                  expected_answer_points=["Seattle", "widgets"], multi_hop=True, must_cite=True),
        EvalQuery(id="ctrl-1", question="In which city does Globex operate?", content_type="narrative",
                  relevant_source_ids=["globex.md"], expected_answer_points=["Tokyo"], must_cite=True),
    ])
    cp = str(tmp_path / "ingest_checkpoint.json")
    jsonl = str(tmp_path / "rows.jsonl")

    ckpt = br.phase1_ingest(factory=batch_factory, settings=settings, llm=llm,
                            corpus_dir=str(corpus), checkpoint_path=cp)
    assert ckpt.skipped == []
    br.phase2_score(factory=batch_factory, settings=settings, llm=llm, eval_set=es,
                    checkpoint=ckpt, jsonl_path=jsonl)
    result = br.phase3_report(jsonl)

    stoa_rows = result.rows_by_arm["stoa"]
    stoa_mh = next(r for r in stoa_rows if r.query_id == "mh-1")
    assert not stoa_mh.error, stoa_mh.error
    assert not math.isnan(stoa_mh.all_recall) and 0.0 <= stoa_mh.all_recall <= 1.0
