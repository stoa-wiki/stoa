"""Unit tests for the per-bucket REPORT/aggregation layer (stoa.eval.bench.report).

Pure Python — no DB, no LLM, no network, no git, no wall-clock. All fixtures are synthetic
``BenchRow`` objects; determinism comes from the reused seeded scorers only.
"""
import json
import math

from stoa.eval.bench.report import (
    BenchRow,
    aggregate_by_bucket,
    bucket_of,
    build_report,
    render_bench_markdown,
    to_json,
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _row(query_id, arm, **kw):
    """Build a BenchRow, defaulting ``bucket`` from ``bucket_of(query_id)``."""
    bucket = kw.pop("bucket", None) or bucket_of(query_id)
    return BenchRow(query_id=query_id, bucket=bucket, arm=arm, **kw)


def _sample_rows_by_arm():
    """2 buckets (multi_hop answerable + unanswerable) x 3 arms.

    multi_hop: naive hits mh-1 only; stoa hits mh-1/2/3 → stoa fixes mh-2,mh-3 (b_fixed=2),
    breaks nothing (b_broke=0). closed_book leaves retrieval metrics NaN (no retrieval).
    unanswerable: naive answers (declined=False) both; stoa correctly declines both → b_fixed=2.
    """
    closed = [
        _row("mh-1", "closed_book", answer_hit=False),
        _row("mh-2", "closed_book", answer_hit=False),
        _row("mh-3", "closed_book", answer_hit=False),
        _row("mh-4", "closed_book", answer_hit=False),
        _row("noans-1", "closed_book", no_answer_expected=True, declined=True),
        _row("noans-2", "closed_book", no_answer_expected=True, declined=False),
    ]
    naive = [
        _row("mh-1", "naive", answer_hit=True, answer_point_f1=0.9, crag=1,
             all_recall=0.5, primary_gold_source="docA"),
        _row("mh-2", "naive", answer_hit=False, answer_point_f1=0.2, crag=-1,
             all_recall=0.0, primary_gold_source="docA"),
        _row("mh-3", "naive", answer_hit=False, answer_point_f1=0.3, crag=-1,
             all_recall=0.0, primary_gold_source="docB"),
        _row("mh-4", "naive", answer_hit=False, answer_point_f1=0.1, crag=-1,
             all_recall=0.0, primary_gold_source="docB"),
        _row("noans-1", "naive", no_answer_expected=True, declined=False, crag=-1),
        _row("noans-2", "naive", no_answer_expected=True, declined=False, crag=-1),
    ]
    stoa = [
        _row("mh-1", "stoa", answer_hit=True, answer_point_f1=0.95, crag=1,
             all_recall=1.0, primary_gold_source="docA"),
        _row("mh-2", "stoa", answer_hit=True, answer_point_f1=0.85, crag=1,
             all_recall=1.0, primary_gold_source="docA"),
        _row("mh-3", "stoa", answer_hit=True, answer_point_f1=0.80, crag=1,
             all_recall=1.0, primary_gold_source="docB"),
        _row("mh-4", "stoa", answer_hit=False, answer_point_f1=0.4, crag=-1,
             all_recall=0.5, primary_gold_source="docB"),
        _row("noans-1", "stoa", no_answer_expected=True, declined=True, crag=1),
        _row("noans-2", "stoa", no_answer_expected=True, declined=True, crag=1),
    ]
    return {"closed_book": closed, "naive": naive, "stoa": stoa}


# ---------------------------------------------------------------------------
# 1) bucket_of
# ---------------------------------------------------------------------------

def test_bucket_of_prefix_map():
    assert bucket_of("mh-001") == "multi_hop"
    assert bucket_of("alias-1") == "alias"
    assert bucket_of("temp-1") == "temporal"
    assert bucket_of("hn-1") == "hard_negative"
    assert bucket_of("noans-1") == "unanswerable"
    assert bucket_of("ctrl-1") == "control"


def test_bucket_of_unknown_prefix_is_other():
    assert bucket_of("zzz-1") == "other"
    assert bucket_of("") == "other"
    assert bucket_of("multihop-no-dash") == "other"


# ---------------------------------------------------------------------------
# 2) aggregate_by_bucket
# ---------------------------------------------------------------------------

def test_aggregate_groups_by_bucket():
    rows = [
        _row("mh-1", "stoa", answer_point_f1=1.0),
        _row("mh-2", "stoa", answer_point_f1=0.0),
        _row("alias-1", "stoa", answer_point_f1=0.5),
    ]
    agg = aggregate_by_bucket(rows)
    assert set(agg) == {"multi_hop", "alias"}
    assert agg["multi_hop"]["n"] == 2
    assert agg["alias"]["n"] == 1


def test_aggregate_nan_excluded_from_mean():
    # one NaN + one 1.0 → mean is 1.0 (NaN row skipped), but n counts both rows.
    rows = [
        _row("mh-1", "stoa", answer_point_f1=float("nan")),
        _row("mh-2", "stoa", answer_point_f1=1.0),
    ]
    agg = aggregate_by_bucket(rows)
    assert agg["multi_hop"]["answer_point_f1"] == 1.0
    assert agg["multi_hop"]["n"] == 2


def test_aggregate_all_nan_metric_is_nan():
    # closed_book rows leave all_recall at its NaN default → the mean is undefined (NaN).
    rows = [_row("mh-1", "closed_book"), _row("mh-2", "closed_book")]
    agg = aggregate_by_bucket(rows)
    assert math.isnan(agg["multi_hop"]["all_recall"])


def test_aggregate_attaches_ci_dicts_for_headline_metrics():
    rows = [
        _row(f"mh-{i}", "stoa", answer_point_f1=0.5 + 0.05 * i, crag=1,
             primary_gold_source=f"doc{i % 2}")
        for i in range(6)
    ]
    agg = aggregate_by_bucket(rows)
    b = agg["multi_hop"]
    assert set(b["answer_point_f1_ci"]) == {"mean", "lo", "hi"}
    assert set(b["crag_ci"]) == {"mean", "lo", "hi"}
    # CI point estimate == the NaN-skipping mean of the same values.
    assert math.isclose(b["answer_point_f1_ci"]["mean"], b["answer_point_f1"])
    assert b["answer_point_f1_ci"]["lo"] <= b["answer_point_f1_ci"]["mean"] <= b["answer_point_f1_ci"]["hi"]


def test_aggregate_computes_all_numeric_metrics_mean():
    rows = [
        _row("mh-1", "stoa", answer_point_f1=0.4, crag=1, all_recall=0.0,
             ndcg=1.0, mrr=0.5, citation_precision=0.2, citation_coverage=0.8,
             wall_ms=100.0, output_tokens=10.0, llm_calls=1.0, passage_recall=0.0),
        _row("mh-2", "stoa", answer_point_f1=0.6, crag=-1, all_recall=1.0,
             ndcg=0.0, mrr=1.0, citation_precision=0.8, citation_coverage=0.2,
             wall_ms=300.0, output_tokens=30.0, llm_calls=3.0, passage_recall=1.0),
    ]
    b = aggregate_by_bucket(rows)["multi_hop"]
    assert math.isclose(b["answer_point_f1"], 0.5)
    assert math.isclose(b["crag"], 0.0)
    assert math.isclose(b["all_recall"], 0.5)
    assert math.isclose(b["wall_ms"], 200.0)
    assert math.isclose(b["llm_calls"], 2.0)


def test_aggregate_empty_is_empty_dict():
    assert aggregate_by_bucket([]) == {}


# ---------------------------------------------------------------------------
# 3) build_report — per arm per bucket + stoa-vs-naive McNemar
# ---------------------------------------------------------------------------

def test_build_report_has_all_arms_and_buckets():
    rep = build_report(_sample_rows_by_arm())
    assert set(rep.arms) == {"closed_book", "naive", "stoa"}
    for arm in ("closed_book", "naive", "stoa"):
        assert set(rep.arms[arm].buckets) == {"multi_hop", "unanswerable"}
    assert rep.arms["stoa"].buckets["multi_hop"]["n"] == 4


def test_build_report_stoa_vs_naive_mcnemar_multi_hop():
    rep = build_report(_sample_rows_by_arm())
    comp = rep.comparisons["multi_hop"]
    # answerable pass = answer_hit: stoa fixes mh-2 & mh-3, breaks none.
    assert comp.b_fixed == 2
    assert comp.b_broke == 0
    assert comp.n_discordant == 2
    assert 0.0 <= comp.p_value <= 1.0


def test_build_report_stoa_vs_naive_mcnemar_unanswerable_uses_declined():
    rep = build_report(_sample_rows_by_arm())
    comp = rep.comparisons["unanswerable"]
    # unanswerable pass = declined: stoa declines both, naive declines neither.
    assert comp.b_fixed == 2
    assert comp.b_broke == 0


def test_build_report_no_comparison_without_both_arms():
    # only a stoa arm → no paired stoa-vs-naive comparison possible.
    rep = build_report({"stoa": [_row("mh-1", "stoa", answer_hit=True)]})
    assert rep.comparisons == {}
    assert "multi_hop" in rep.arms["stoa"].buckets


# ---------------------------------------------------------------------------
# 4) render_bench_markdown
# ---------------------------------------------------------------------------

def test_render_contains_buckets_arms_and_mcnemar():
    md = render_bench_markdown(build_report(_sample_rows_by_arm()))
    # every bucket present
    assert "multi_hop" in md
    assert "unanswerable" in md
    # a column per arm
    for arm in ("closed_book", "naive", "stoa"):
        assert arm in md
    # the headline metric rows
    assert "answer_point_f1" in md
    assert "crag" in md
    # a McNemar stoa-vs-naive line with the discordant counts + p-value
    assert "McNemar" in md
    assert "b_fixed" in md and "b_broke" in md and "p=" in md


def test_render_shows_mean_ci_for_answer_point_f1():
    md = render_bench_markdown(build_report(_sample_rows_by_arm()))
    # mean_ci_str renders a bracketed interval, e.g. "0.87 [..]"
    assert "[" in md and "]" in md


# ---------------------------------------------------------------------------
# 5) to_json
# ---------------------------------------------------------------------------

def test_to_json_is_serializable_and_round_trips():
    rep = build_report(_sample_rows_by_arm())
    d = to_json(rep)
    # allow_nan=False proves no NaN leaked into the JSON (they became null).
    s = json.dumps(d, allow_nan=False)
    d2 = json.loads(s)
    assert d2["comparisons"]["multi_hop"]["b_fixed"] == 2
    assert d2["comparisons"]["multi_hop"]["b_broke"] == 0
    assert d2["arms"]["stoa"]["buckets"]["multi_hop"]["n"] == 4


def test_to_json_converts_nan_to_null():
    rep = build_report(_sample_rows_by_arm())
    d = to_json(rep)
    # closed_book has no retrieval → all_recall mean is NaN → serialized as null (None).
    assert d["arms"]["closed_book"]["buckets"]["multi_hop"]["all_recall"] is None
    # its answer_point_f1 CI is also undefined → all three components null.
    ci = d["arms"]["closed_book"]["buckets"]["multi_hop"]["answer_point_f1_ci"]
    assert ci["mean"] is None and ci["lo"] is None and ci["hi"] is None
