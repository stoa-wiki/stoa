"""Tests for the CAPSTONE public-dataset benchmark integration (``stoa.eval.bench.dataset_run``).

Two tiers, mirroring the discipline in test_bench_batch_run.py / test_bench_runner.py:

* PURE — DatasetRow<->JSONL round-trip (NaN<->null, incl. a closed_book row + an error row),
  ``scored_pairs``, and the pure phase-3 aggregation over synthetic DatasetRows (per-arm mean_ci,
  the paired variant-vs-baseline block, graph-added recall@5, the cost distribution, and the
  Markdown render). No DB, no LLM. Fast, deterministic.
* DB-backed (FakeLLM + testcontainers pg17, via a local ``factory`` sessionmaker fixture that mirrors
  test_bench_batch_run's ``batch_factory``): a TINY 2wiki slice is prepared OFFLINE (cache pre-seeded
  from the committed fixture, no network), phase-1 ingested under FakeLLM, then scored across ALL FOUR
  arms; every (query, arm) produces a row of the expected shape and phase-3 renders. FakeLLM can't
  measure retrieval QUALITY, so these assert SHAPE.
"""
import json
import math
import shutil
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

import stoa.eval.bench.batch_run as br
import stoa.eval.bench.dataset_run as dr
from stoa.config import Settings
from stoa.eval.bench.datasets import prepare_dataset
from stoa.eval.fixtures import load_eval_set
from stoa.models import Base
from stoa.providers.llm import FakeLLM

_FIX = Path(__file__).parent / "fixtures" / "bench_datasets"


# -- local fixtures / helpers ------------------------------------------------------------------------
@pytest.fixture()
def factory(pg_url):
    """A sessionmaker over a freshly-migrated pgvector DB — mirrors test_bench_batch_run's
    ``batch_factory`` (dataset_run opens its OWN per-unit ``session_scope`` from it). Skips when no
    database is reachable (pg_url handles the skip)."""
    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    f = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    yield f
    engine.dispose()


def _noop_sleep(_seconds):
    return None


def _generic_extraction_json():
    """A generic always-valid extraction payload, reused for EVERY FakeLLM call (cycled), so ingest
    never breaks on a mis-cycled response."""
    return json.dumps({
        "entities": [{"name": "Company", "type": "org", "summary": "A generic company"}],
        "relationships": [],
        "claims": [{"entity": "Company", "text": "A company exists"}],
    })


def _fake_llm():
    return FakeLLM(responses=[_generic_extraction_json()])


# =====================================================================================================
# PURE: DatasetRow <-> JSONL round-trip
# =====================================================================================================
def test_dataset_row_jsonl_roundtrip_preserves_nan_and_values(tmp_path):
    """A closed_book row (NaN retrieval metrics), a finite naive row, and an error row all survive an
    append->load round-trip: NaN float-metric fields come back NaN, and finite/bool/str fields are
    exactly preserved."""
    closed = dr.DatasetRow(dataset="2wiki", query_id="mh-1", arm="closed_book", bucket="multi_hop",
                           answer_em=0.0, answer_f1=0.3, truthfulness=-1.0, declined=False,
                           llm_calls=1.0, output_tokens=12.0, wall_ms=5.0)   # retrieval metrics NaN
    naive = dr.DatasetRow(dataset="2wiki", query_id="mh-1", arm="naive", bucket="multi_hop",
                          primary_gold_source="foo.md",
                          seed_all_recall=0.0, context_all_recall=1.0, cited_all_recall=0.0,
                          seed_recall_at_5=0.4, recall_at_2=0.3, recall_at_5=0.5,
                          cited_recall_at_5=0.3, ndcg_at_5=0.4, mrr_score=0.5, answer_em=0.0,
                          answer_f1=0.4, support_f1=0.3, truthfulness=-1.0, declined=False,
                          llm_calls=2.0, retrieval_calls=1.0, output_tokens=20.0, wall_ms=7.0)
    errored = dr.DatasetRow(dataset="2wiki", query_id="mh-2", arm="stoa", bucket="multi_hop",
                            error="RuntimeError('boom')")

    jsonl = str(tmp_path / "rows.jsonl")
    for row in (closed, naive, errored):
        dr.append_row(jsonl, row)
    loaded = dr.load_rows(jsonl)
    assert len(loaded) == 3
    lc, ln, le = loaded

    # (a) closed_book: retrieval metrics round-trip as NaN; answer + cost fields preserved.
    for fld in ("seed_all_recall", "context_all_recall", "cited_all_recall", "seed_recall_at_5",
                "recall_at_2", "recall_at_5", "cited_recall_at_5", "ndcg_at_5", "mrr_score",
                "support_f1", "retrieval_calls"):
        assert math.isnan(getattr(lc, fld)), fld
    assert lc.answer_em == 0.0 and lc.answer_f1 == 0.3 and lc.truthfulness == -1.0
    assert lc.declined is False
    assert lc.llm_calls == 1.0 and lc.output_tokens == 12.0 and lc.wall_ms == 5.0
    assert lc.dataset == "2wiki" and lc.query_id == "mh-1" and lc.arm == "closed_book"
    assert lc.bucket == "multi_hop"

    # (b) finite naive row: every value preserved exactly.
    assert ln.seed_all_recall == 0.0 and ln.context_all_recall == 1.0 and ln.recall_at_5 == 0.5
    assert ln.recall_at_2 == 0.3 and ln.ndcg_at_5 == 0.4 and ln.mrr_score == 0.5
    assert ln.support_f1 == 0.3 and ln.truthfulness == -1.0 and ln.retrieval_calls == 1.0
    assert ln.primary_gold_source == "foo.md" and ln.error == ""

    # (c) error row: the error string preserved; NaN metric fields stay NaN.
    assert le.error == "RuntimeError('boom')"
    assert math.isnan(le.recall_at_5) and math.isnan(le.answer_f1) and math.isnan(le.truthfulness)


def test_row_to_jsonobj_is_valid_json_with_null_for_nan(tmp_path):
    """row_to_jsonobj maps NaN float fields to JSON null so the emitted line is valid JSON
    (json.dumps allow_nan=False succeeds)."""
    row = dr.DatasetRow(dataset="hotpotqa", query_id="mh-9", arm="closed_book", bucket="multi_hop",
                        answer_em=1.0, answer_f1=1.0, truthfulness=1.0, llm_calls=3.0)
    obj = dr.row_to_jsonobj(row)
    assert obj["recall_at_5"] is None and obj["seed_all_recall"] is None  # NaN -> null
    assert obj["answer_em"] == 1.0 and obj["truthfulness"] == 1.0
    json.dumps(obj, allow_nan=False)                                       # valid JSON
    back = dr.row_from_jsonobj(obj)
    assert back.answer_em == 1.0 and math.isnan(back.recall_at_5)


def test_load_rows_missing_is_empty(tmp_path):
    assert dr.load_rows(str(tmp_path / "nope.jsonl")) == []
    assert dr.load_rows_by_arm(str(tmp_path / "nope.jsonl")) == {}
    assert dr.scored_pairs(str(tmp_path / "nope.jsonl")) == set()


def test_scored_pairs_from_jsonl(tmp_path):
    jsonl = str(tmp_path / "rows.jsonl")
    for qid, arm in [("mh-1", "closed_book"), ("mh-1", "naive"), ("mh-1", "stoa"),
                     ("mh-1", "iterative"), ("mh-2", "closed_book")]:
        dr.append_row(jsonl, dr.DatasetRow(dataset="2wiki", query_id=qid, arm=arm, bucket="multi_hop"))
    assert dr.scored_pairs(jsonl) == {
        ("mh-1", "closed_book"), ("mh-1", "naive"), ("mh-1", "stoa"),
        ("mh-1", "iterative"), ("mh-2", "closed_book"),
    }
    by_arm = dr.load_rows_by_arm(jsonl)
    assert set(by_arm) == {"closed_book", "naive", "stoa", "iterative"}
    assert len(by_arm["closed_book"]) == 2


# =====================================================================================================
# PURE: phase3_report aggregation + render
# =====================================================================================================
_ARM_PROFILE = {
    # arm -> dict of metric values (closed_book leaves retrieval metrics NaN by omission)
    "closed_book": dict(answer_em=0.0, answer_f1=0.2, truthfulness=-1.0,
                        llm_calls=1.0, output_tokens=30.0, wall_ms=50.0),
    "naive": dict(seed_all_recall=0.0, context_all_recall=0.0, cited_all_recall=0.0,
                  seed_recall_at_5=0.4, recall_at_2=0.3, recall_at_5=0.5, cited_recall_at_5=0.3,
                  ndcg_at_5=0.4, mrr_score=0.5, answer_em=0.0, answer_f1=0.4, support_f1=0.3,
                  truthfulness=-1.0, llm_calls=1.0, retrieval_calls=1.0, output_tokens=40.0,
                  wall_ms=100.0),
    "stoa": dict(seed_all_recall=1.0, context_all_recall=1.0, cited_all_recall=1.0,
                 seed_recall_at_5=0.5, recall_at_2=0.7, recall_at_5=0.9, cited_recall_at_5=0.8,
                 ndcg_at_5=0.85, mrr_score=0.9, answer_em=1.0, answer_f1=0.9, support_f1=0.8,
                 truthfulness=1.0, llm_calls=1.0, retrieval_calls=1.0, output_tokens=45.0,
                 wall_ms=120.0),
    "iterative": dict(seed_all_recall=0.5, context_all_recall=1.0, cited_all_recall=0.5,
                      seed_recall_at_5=0.45, recall_at_2=0.5, recall_at_5=0.7, cited_recall_at_5=0.6,
                      ndcg_at_5=0.6, mrr_score=0.7, answer_em=1.0, answer_f1=0.7, support_f1=0.6,
                      truthfulness=1.0, llm_calls=6.0, retrieval_calls=3.0, output_tokens=200.0,
                      wall_ms=800.0),
}


def _write_synthetic_rows(jsonl):
    """Three multi_hop queries per arm, distinct primary_gold_source per query (so the clustered
    bootstrap sees >1 cluster). stoa/iterative beat naive on every headline metric."""
    golds = ["a.md", "b.md", "c.md"]
    for i, gold in enumerate(golds, 1):
        for arm, prof in _ARM_PROFILE.items():
            dr.append_row(jsonl, dr.DatasetRow(
                dataset="2wiki", query_id=f"mh-{i}", arm=arm, bucket="multi_hop",
                primary_gold_source=gold, declined=False, **prof))


def test_phase3_report_aggregates_paired_cost_and_graph_added(tmp_path):
    jsonl = str(tmp_path / "rows.jsonl")
    _write_synthetic_rows(jsonl)
    result = dr.phase3_report(jsonl, dataset="2wiki")

    assert result["dataset"] == "2wiki"
    assert result["baseline"] == "naive" and result["variant"] == "stoa"
    assert result["n_rows"] == 12

    # per-arm mean_ci computed for each metric (mean + lo/hi + n present).
    for arm in ("closed_book", "naive", "stoa", "iterative"):
        m = result["arms"][arm]["metrics"]
        for metric in ("answer_f1", "answer_em", "truthfulness"):
            assert {"mean", "lo", "hi", "n"} <= set(m[metric]), (arm, metric)
    # naive recall_at_5 mean is exactly its (constant) sample mean.
    assert abs(result["arms"]["naive"]["metrics"]["recall_at_5"]["mean"] - 0.5) < 1e-9
    assert abs(result["arms"]["stoa"]["metrics"]["recall_at_5"]["mean"] - 0.9) < 1e-9

    # headline paired variant-vs-baseline block: diff + randomization p + holm present, all favor stoa.
    for metric in ("recall_at_5", "answer_f1", "answer_em", "truthfulness", "cited_recall_at_5"):
        p = result["paired"][metric]
        assert {"mean_diff", "lo", "hi", "n", "observed_diff", "p_value", "holm_p"} <= set(p), metric
        assert p["mean_diff"] > 0.0, metric          # stoa beats naive
        assert 0.0 <= p["p_value"] <= 1.0
    # McNemar on EM-correct: naive em=0 everywhere, stoa em=1 everywhere -> 3 fixed, 0 broke.
    assert result["mcnemar"]["b_fixed"] == 3 and result["mcnemar"]["b_broke"] == 0

    # graph-added recall@5 per retrieval arm = mean(recall@5) - mean(seed_recall@5); none for closed_book.
    assert abs(result["arms"]["stoa"]["graph_added_recall_at_5"] - (0.9 - 0.5)) < 1e-9
    assert abs(result["arms"]["naive"]["graph_added_recall_at_5"] - (0.5 - 0.4)) < 1e-9
    assert result["arms"]["closed_book"].get("graph_added_recall_at_5") is None

    # cost distribution per arm: mean/median/p90 for every cost field.
    for arm in ("closed_book", "naive", "stoa", "iterative"):
        cost = result["arms"][arm]["cost"]
        for field in ("llm_calls", "retrieval_calls", "output_tokens", "wall_ms"):
            assert {"mean", "median", "p90"} <= set(cost[field]), (arm, field)
    assert abs(result["arms"]["iterative"]["cost"]["output_tokens"]["mean"] - 200.0) < 1e-9

    # the whole result is JSON-safe (NaN -> null): closed_book retrieval_calls is all-NaN -> null.
    json.dumps(result, allow_nan=False)
    assert result["arms"]["closed_book"]["cost"]["retrieval_calls"]["mean"] is None


def test_render_dataset_report_has_headers_crag_and_significance(tmp_path):
    jsonl = str(tmp_path / "rows.jsonl")
    _write_synthetic_rows(jsonl)
    out = dr.render_dataset_report(dr.phase3_report(jsonl, dataset="2wiki"))

    # section headers
    assert "2wiki" in out
    assert "Per-arm metrics" in out
    assert "Cost" in out
    # the truthfulness metric is labeled as the CRAG score
    assert "truthfulness (CRAG)" in out
    # the paired significance block (Delta / CI / randomization p / holm / McNemar)
    assert "Paired significance" in out
    assert "McNemar" in out
    assert "recall_at_5" in out
    # one-line graph-added recall@5
    assert "graph-added recall@5" in out.lower()


# =====================================================================================================
# DB-backed: prepare (offline) -> phase1 ingest -> phase2 score (all 4 arms) -> phase3 render
# =====================================================================================================
def test_dataset_run_end_to_end_all_arms(factory, tmp_path):
    """A tiny 2wiki slice (n=2), prepared OFFLINE from the committed fixture, is ingested under FakeLLM
    and scored across all four arms. Every (query, arm) produces a row of the expected shape:
    closed_book has NaN retrieval metrics; naive/stoa/iterative carry FINITE recalls; iterative reports
    retrieval_calls >= 1. Then phase-3 renders. SHAPE only (FakeLLM can't measure quality)."""
    # prepare OFFLINE: seed the cache under the exact cache_name so no download happens.
    cache = tmp_path / "cache"
    cache.mkdir()
    shutil.copy(_FIX / "2wiki_dev_sample.json", cache / "2wiki_dev.json")
    corpus = tmp_path / "corpus"
    qpath = tmp_path / "queries.yaml"
    prepare_dataset("2wiki", n=2, seed=1, cache_dir=str(cache), out_corpus_dir=str(corpus),
                    out_queries_path=str(qpath), seed_k=10)
    es = load_eval_set(str(qpath))
    n_q = len(es.queries)
    assert n_q == 2

    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    cp = str(tmp_path / "ingest_checkpoint.json")
    jsonl = str(tmp_path / "rows.jsonl")

    ckpt = br.phase1_ingest(factory=factory, settings=settings, llm=_fake_llm(),
                            corpus_dir=str(corpus), checkpoint_path=cp, _sleep=_noop_sleep)
    assert ckpt.skipped == []
    assert ckpt.brain_id

    dr.phase2_score_dataset(factory=factory, settings=settings, llm=_fake_llm(), eval_set=es,
                            checkpoint=ckpt, jsonl_path=jsonl, dataset="2wiki", _sleep=_noop_sleep)

    by_arm = dr.load_rows_by_arm(jsonl)
    for arm in ("closed_book", "naive", "stoa", "iterative"):
        assert len(by_arm[arm]) == n_q
        assert all(not r.error for r in by_arm[arm]), [r.error for r in by_arm[arm] if r.error]
        assert all(r.dataset == "2wiki" and r.bucket == "multi_hop" for r in by_arm[arm])

    # closed_book: no retrieval -> NaN retrieval metrics; but answer/cost fields are metered finite.
    for r in by_arm["closed_book"]:
        assert math.isnan(r.seed_all_recall) and math.isnan(r.recall_at_5)
        assert math.isnan(r.retrieval_calls)
        assert not math.isnan(r.llm_calls) and not math.isnan(r.output_tokens)

    # retrieval arms: FINITE recalls (gold non-empty -> defined) + finite answer metrics.
    for arm in ("naive", "stoa", "iterative"):
        for r in by_arm[arm]:
            assert not math.isnan(r.seed_all_recall), arm
            assert not math.isnan(r.recall_at_5), arm
            assert not math.isnan(r.answer_f1), arm
            assert not math.isnan(r.truthfulness), arm

    # iterative reports its own multi-round cost.
    for r in by_arm["iterative"]:
        assert r.retrieval_calls >= 1

    # idempotent: a second pass adds no duplicate pair.
    before = dr.scored_pairs(jsonl)
    dr.phase2_score_dataset(factory=factory, settings=settings, llm=_fake_llm(), eval_set=es,
                            checkpoint=ckpt, jsonl_path=jsonl, dataset="2wiki", _sleep=_noop_sleep)
    assert dr.scored_pairs(jsonl) == before
    assert len(dr.load_rows(jsonl)) == n_q * 4

    # phase-3 renders + is JSON-safe.
    result = dr.phase3_report(jsonl, dataset="2wiki")
    out = dr.render_dataset_report(result)
    assert "2wiki" in out and "Per-arm metrics" in out
    json.dumps(result, allow_nan=False)


# ── PURE: the constant short-answer reader (the retriever+reader-protocol fix) ──────────────────────
class _FakeReader:
    """Records the prompt(s) it was asked to complete and returns a canned (padded) answer."""
    def __init__(self, answer: str = "Neptune"):
        self.answer = answer
        self.prompts: list[str] = []

    def complete(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return f"   {self.answer}   "  # leading/trailing ws → verifies the caller strips


def test_read_short_answer_with_context_embeds_it_strips_and_asks_terse():
    r = _FakeReader("Neptune")
    out = dr._read_short_answer(r, "What datastore does Atlas use?",
                                ["Atlas uses Neptune.", "Vega uses Redshift."])
    assert out == "Neptune"                        # stripped
    p = r.prompts[0]
    assert "Atlas uses Neptune." in p and "Vega uses Redshift." in p and "Context:" in p
    assert "What datastore does Atlas use?" in p
    assert "SHORTEST" in p                          # the terse-answer instruction is present


def test_read_short_answer_empty_context_uses_prior_knowledge_branch():
    r = _FakeReader("I don't know")
    out = dr._read_short_answer(r, "Q?", [])
    assert out == "I don't know"
    p = r.prompts[0]
    assert "your own knowledge" in p and "Context:" not in p   # no-context branch, no context block


def test_read_short_answer_caps_context_at_max_ctx():
    r = _FakeReader("x")
    dr._read_short_answer(r, "Q?", ["AA", "BB", "CC", "DD"], max_ctx=2)
    p = r.prompts[0]
    assert "AA" in p and "BB" in p and "CC" not in p and "DD" not in p   # only the first max_ctx passages
