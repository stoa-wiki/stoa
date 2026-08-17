"""Tests for the honest-benchmark RUNNER (honesty gate + orchestration).

Two tiers:
* PURE — the honesty gate over synthetic BenchRows (no DB/LLM). Fast, deterministic.
* WIRING — run_bench end-to-end over a tiny temp corpus + inline EvalSet under FakeLLM, on a real
  Postgres (the db_session fixture spins pgvector via testcontainers). FakeLLM can't measure real
  retrieval QUALITY, so these assert SHAPE/wiring — all three arms present, the gated buckets
  survive, per-(query, arm) failures are isolated, and the GateResult is populated.
"""
import json
import math

from stoa.config import Settings
from stoa.eval.fixtures import EvalQuery, EvalSet
from stoa.eval.bench.report import BenchRow, to_json
from stoa.eval.bench.runner import (
    GateResult,
    BenchRunResult,
    honesty_gate,
    run_bench,
)
from stoa.providers.llm import FakeLLM


# ── D1: honesty_gate (pure) ─────────────────────────────────────────────────────────────────────
def _naive_row(query_id, bucket, *, all_recall=float("nan"), answer_hit=False,
               answer_point_f1=float("nan"), no_answer_expected=False):
    return BenchRow(query_id=query_id, bucket=bucket, arm="naive",
                    no_answer_expected=no_answer_expected, all_recall=all_recall,
                    answer_hit=answer_hit, answer_point_f1=answer_point_f1)


def test_honesty_gate_excludes_too_easy_hard_bucket_query():
    """A gated-bucket (multi_hop) query the NAIVE arm already solves (all gold retrieved AND the
    answer hits every point) is TOO EASY → excluded; a harder one in the same bucket is kept."""
    easy = _naive_row("mh-1", "multi_hop", all_recall=1.0, answer_hit=True)
    hard = _naive_row("mh-2", "multi_hop", all_recall=0.5, answer_hit=False)
    res = honesty_gate([easy, hard])
    assert isinstance(res, GateResult)
    assert res.excluded_ids == ["mh-1"]
    assert res.kept_ids == ["mh-2"]
    assert res.pass_rate_by_bucket["multi_hop"] == 0.5


def test_honesty_gate_solved_needs_both_recall_and_answer():
    """Solved requires BOTH: full retrieval alone (answer wrong) is kept, and a right answer with
    incomplete retrieval is kept. Only the query satisfying both is excluded."""
    recall_only = _naive_row("hn-1", "hard_negative", all_recall=1.0, answer_hit=False)
    answer_only = _naive_row("hn-2", "hard_negative", all_recall=0.0, answer_hit=True)
    res = honesty_gate([recall_only, answer_only])
    assert res.excluded_ids == []
    assert set(res.kept_ids) == {"hn-1", "hn-2"}
    assert res.pass_rate_by_bucket["hard_negative"] == 1.0


def test_honesty_gate_f1_threshold_satisfies_answer_correctness():
    """answer_hit False but answer_point_f1 >= threshold ALSO counts the answer as correct (so with
    full recall the query is excluded); below threshold it is kept."""
    above = _naive_row("alias-1", "alias", all_recall=1.0, answer_hit=False, answer_point_f1=0.75)
    below = _naive_row("alias-2", "alias", all_recall=1.0, answer_hit=False, answer_point_f1=0.4)
    res = honesty_gate([above, below], f1_threshold=0.6)
    assert res.excluded_ids == ["alias-1"]
    assert res.kept_ids == ["alias-2"]


def test_honesty_gate_never_gates_control_or_unanswerable():
    """Un-gated buckets (control / unanswerable / other) are ALWAYS kept — even a control query the
    naive arm fully solves — and never appear in pass_rate_by_bucket (only gated buckets do)."""
    ctrl = _naive_row("ctrl-1", "control", all_recall=1.0, answer_hit=True)
    noans = _naive_row("noans-1", "unanswerable", no_answer_expected=True, answer_hit=True)
    other = _naive_row("misc-1", "other", all_recall=1.0, answer_hit=True)
    res = honesty_gate([ctrl, noans, other])
    assert set(res.kept_ids) == {"ctrl-1", "noans-1", "misc-1"}
    assert res.excluded_ids == []
    assert res.pass_rate_by_bucket == {}


def test_honesty_gate_nan_recall_is_not_solved():
    """A naive row with NaN all_recall (e.g. an errored/unmeasured row) can never be 'solved' — the
    >= comparison is False for NaN — so it is kept, never silently dropped."""
    errored = _naive_row("temp-1", "temporal", all_recall=float("nan"), answer_hit=True,
                         answer_point_f1=float("nan"))
    res = honesty_gate([errored])
    assert res.kept_ids == ["temp-1"]
    assert res.excluded_ids == []
    assert res.pass_rate_by_bucket["temporal"] == 1.0


# ── D2: run_bench wiring (DB-backed, FakeLLM) ─────────────────────────────────────────────────────
def _generic_extraction_json():
    """A generic, always-valid extraction payload. Reused for EVERY FakeLLM call so ingest can never
    break on a mis-cycled response (a non-JSON EXTRACT call would skip the doc). It deliberately
    mentions NONE of the eval's expected_answer_points, so the JSON that FakeLLM also returns as the
    'answer' never accidentally 'hits' a point — keeping the honesty gate's decision deterministic."""
    return json.dumps({
        "entities": [{"name": "Company", "type": "org", "summary": "A generic company"}],
        "relationships": [],
        "claims": [{"entity": "Company", "text": "A company exists"}],
    })


def _bench_corpus(tmp_path):
    corpus = tmp_path / "corpus"; corpus.mkdir()
    (corpus / "acme.md").write_text("Acme is based in Seattle. It builds widgets.")
    (corpus / "globex.md").write_text("Globex operates in Tokyo. It manufactures gadgets.")
    return corpus


def _bench_eval_set():
    """One query per requested bucket: multi_hop (mh-), unanswerable (noans-), control (ctrl-),
    alias (alias-). expected_answer_points are tokens ABSENT from the FakeLLM answer, so no gated
    query is spuriously judged 'solved' by the naive arm."""
    return EvalSet(seed_k=8, queries=[
        EvalQuery(id="mh-1", question="Where do Acme and Globex operate?", content_type="narrative",
                  relevant_source_ids=["acme.md", "globex.md"],
                  expected_answer_points=["Seattle", "Tokyo"], multi_hop=True, must_cite=True),
        EvalQuery(id="noans-1", question="What is Acme's stock price?", content_type="narrative",
                  relevant_source_ids=[], no_answer_expected=True, must_cite=False),
        EvalQuery(id="ctrl-1", question="What does Acme build?", content_type="narrative",
                  relevant_source_ids=["acme.md"], expected_answer_points=["widgets"], must_cite=True),
        EvalQuery(id="alias-1", question="Where is Acme based?", content_type="narrative",
                  relevant_source_ids=["acme.md"], expected_answer_points=["Seattle"],
                  named_thing="alias", must_cite=True),
    ])


def test_run_bench_wiring_all_arms_and_gated_buckets(db_session, tmp_path):
    """run_bench returns a BenchRunResult whose report carries all three arms and the gated buckets,
    with the GateResult populated. FakeLLM can't measure retrieval QUALITY — we assert SHAPE."""
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    llm = FakeLLM(responses=[_generic_extraction_json()])
    result = run_bench(session=db_session, settings=settings, llm=llm,
                       eval_set=_bench_eval_set(), corpus_dir=str(_bench_corpus(tmp_path)))

    assert isinstance(result, BenchRunResult)
    # every (query, arm) produced a row (3 arms × 4 queries), and on the happy path NONE errored —
    # so the shape assertions below reflect real scoring, not silently-errored all-NaN rows.
    for arm in ("closed_book", "naive", "stoa"):
        assert len(result.rows_by_arm[arm]) == 4
        assert all(not r.error for r in result.rows_by_arm[arm]), \
            [r.error for r in result.rows_by_arm[arm] if r.error]

    j = to_json(result.report)
    assert set(j["arms"]) == {"closed_book", "naive", "stoa"}
    # the JSON is valid with NaN → null (aggregation sentinels round-trip cleanly).
    json.dumps(j, allow_nan=False)

    # gated buckets survive into the report (naive can't solve them under FakeLLM) alongside the
    # always-kept control/unanswerable buckets — for the retrieval arms and closed_book alike.
    for arm in ("closed_book", "naive", "stoa"):
        buckets = set(j["arms"][arm]["buckets"])
        assert {"multi_hop", "alias", "control", "unanswerable"} <= buckets

    # GateResult populated: nothing was too easy, so all four queries are kept; the two GATED buckets
    # report a 1.0 pass rate; the un-gated buckets never appear in pass_rate_by_bucket.
    gate = result.gate
    assert set(gate.kept_ids) == {"mh-1", "noans-1", "ctrl-1", "alias-1"}
    assert gate.excluded_ids == []
    assert gate.pass_rate_by_bucket == {"multi_hop": 1.0, "alias": 1.0}


def test_run_bench_row_shape_and_citation_wiring(db_session, tmp_path):
    """Per-arm row shape: closed_book has NaN retrieval metrics (no retrieval); the retrieval arms
    carry finite retrieval + citation scores (citation scoring wired, not degraded to NaN)."""
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    llm = FakeLLM(responses=[_generic_extraction_json()])
    result = run_bench(session=db_session, settings=settings, llm=llm,
                       eval_set=_bench_eval_set(), corpus_dir=str(_bench_corpus(tmp_path)))

    cb_mh = next(r for r in result.rows_by_arm["closed_book"] if r.query_id == "mh-1")
    assert math.isnan(cb_mh.all_recall) and math.isnan(cb_mh.ndcg)   # no retrieval for closed_book
    assert cb_mh.output_tokens >= 0.0 and cb_mh.llm_calls >= 0.0      # metered

    naive_ctrl = next(r for r in result.rows_by_arm["naive"] if r.query_id == "ctrl-1")
    assert not math.isnan(naive_ctrl.all_recall)                     # answerable → finite recall
    # citation scoring produced finite precision/coverage (not the graceful-degradation NaN path).
    assert 0.0 <= naive_ctrl.citation_precision <= 1.0
    assert 0.0 <= naive_ctrl.citation_coverage <= 1.0
    assert naive_ctrl.wall_ms >= 0.0


def test_run_bench_isolates_per_query_arm_failure(db_session, tmp_path, monkeypatch):
    """One arm's retrieve() blowing up must NOT sink the run: it records an all-NaN error row and the
    other arms/queries still score. Mirrors eval.run's per-query savepoint isolation."""
    import stoa.eval.bench.runner as runner_mod

    real_retrieve = runner_mod.retrieve
    calls = {"n": 0}

    def flaky_retrieve(**kw):
        calls["n"] += 1
        if calls["n"] == 1:          # fail the FIRST retrieve (query 1's naive arm)
            raise RuntimeError("provider 429 (simulated)")
        return real_retrieve(**kw)

    monkeypatch.setattr(runner_mod, "retrieve", flaky_retrieve)

    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    llm = FakeLLM(responses=[_generic_extraction_json()])
    result = run_bench(session=db_session, settings=settings, llm=llm,
                       eval_set=_bench_eval_set(), corpus_dir=str(_bench_corpus(tmp_path)))

    # the run COMPLETED with a full row set per arm despite the failure.
    for arm in ("closed_book", "naive", "stoa"):
        assert len(result.rows_by_arm[arm]) == 4

    errored = [r for r in result.rows_by_arm["naive"] if r.error]
    assert len(errored) == 1
    assert "429" in errored[0].error
    assert math.isnan(errored[0].all_recall) and math.isnan(errored[0].answer_point_f1)
    # the corpus survived the savepoint rollback: the OTHER retrieval arm scored normally.
    stoa_ok = [r for r in result.rows_by_arm["stoa"] if not r.error]
    assert len(stoa_ok) == 4

