"""Unit tests for the statistical-significance layer of the honest benchmark
(``stoa.eval.bench.bench_stats``).

Pure Python — no DB, no LLM, no network. All randomized functions take an explicit
integer ``seed`` and use ``random.Random(seed)`` only; determinism is asserted here.

These tests also pin the two REUSE points: ``paired_diff_ci``/``mean_ci`` delegate to
``scoring.clustered_bootstrap_ci`` (cluster resampling proven via CI-width behavior) and
``mcnemar_pass`` delegates to ``metrics.mcnemar`` (equality with the raw result asserted).
"""
import math

import pytest

from stoa.eval.bench.bench_stats import (
    holm_bonferroni,
    mcnemar_pass,
    mean_ci,
    paired_diff_ci,
    randomization_test,
)
from stoa.eval.metrics import mcnemar


# ---------------------------------------------------------------------------
# paired_diff_ci
# ---------------------------------------------------------------------------

def test_paired_diff_ci_constant_beat_exact_mean_and_positive_lo():
    # b beats a by a constant +2 everywhere → mean_diff exact; CI brackets it; lo > 0.
    a = [1.0, 2.0, 3.0, 4.0, 5.0]
    b = [3.0, 4.0, 5.0, 6.0, 7.0]
    clusters = ["c1", "c2", "c3", "c4", "c5"]
    r = paired_diff_ci(a, b, clusters, iters=1000, seed=7)
    assert math.isclose(r["mean_diff"], 2.0)
    assert r["lo"] <= 2.0 <= r["hi"]
    assert r["lo"] > 0.0
    assert r["n"] == 5


def test_paired_diff_ci_mixed_signs_mean_near_zero():
    a = [1.0, 2.0, 3.0, 4.0]
    b = [2.0, 1.0, 4.0, 3.0]  # diffs = +1, -1, +1, -1
    clusters = ["c1", "c2", "c3", "c4"]
    r = paired_diff_ci(a, b, clusters, iters=1000, seed=7)
    assert abs(r["mean_diff"]) < 1e-9


def test_paired_diff_ci_deterministic_same_seed_identical():
    a = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]
    b = [3.0, 4.0, 7.0, 5.0, 10.0, 7.0, 13.0, 10.0]  # varied positive diffs
    clusters = [f"c{i}" for i in range(8)]  # distinct clusters
    r1 = paired_diff_ci(a, b, clusters, iters=1000, seed=42)
    r2 = paired_diff_ci(a, b, clusters, iters=1000, seed=42)
    assert r1["lo"] == r2["lo"]
    assert r1["hi"] == r2["hi"]
    assert r1 == r2


def test_paired_diff_ci_different_seed_same_mean_diff():
    a = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]
    b = [3.0, 4.0, 7.0, 5.0, 10.0, 7.0, 13.0, 10.0]
    clusters = [f"c{i}" for i in range(8)]
    r1 = paired_diff_ci(a, b, clusters, iters=1000, seed=42)
    r3 = paired_diff_ci(a, b, clusters, iters=1000, seed=999)
    # mean_diff is the point estimate — seed-independent (only the CI may move).
    assert r1["mean_diff"] == r3["mean_diff"]


def test_paired_diff_ci_clustering_widens_or_degenerates_vs_distinct():
    # Identical per-item values, two clusterings. All-one-cluster resamples the WHOLE
    # dataset every draw → degenerate (zero-width) CI. All-distinct resamples items →
    # a real, positive-width CI. Proves CLUSTERS (not rows) are resampled.
    a = [0.0] * 6
    b = [1.0, 1.0, 5.0, 5.0, 9.0, 9.0]  # between-cluster spread when distinct
    one_cluster = ["only"] * 6
    distinct = [f"c{i}" for i in range(6)]
    r_one = paired_diff_ci(a, b, one_cluster, iters=2000, seed=3)
    r_dist = paired_diff_ci(a, b, distinct, iters=2000, seed=3)
    assert math.isclose(r_one["mean_diff"], r_dist["mean_diff"])  # same point estimate
    w_one = r_one["hi"] - r_one["lo"]
    w_dist = r_dist["hi"] - r_dist["lo"]
    assert w_one == 0.0            # degenerate — one cluster => whole set every draw
    assert w_dist > 0.0            # distinct clusters => genuine sampling variability
    assert w_one != w_dist


def test_paired_diff_ci_skips_nan_pairs_and_counts_n():
    a = [1.0, 2.0, float("nan"), 4.0, 5.0]  # idx 2 invalid
    b = [3.0, 4.0, 5.0, float("nan"), 7.0]  # idx 3 invalid
    clusters = [f"c{i}" for i in range(5)]
    r = paired_diff_ci(a, b, clusters, iters=1000, seed=7)
    assert r["n"] == 3                       # 3 valid pairs (idx 0, 1, 4)
    assert math.isclose(r["mean_diff"], 2.0)  # valid diffs all +2


def test_paired_diff_ci_length_mismatch_raises():
    with pytest.raises(ValueError):
        paired_diff_ci([1.0, 2.0], [1.0], ["a", "b"])
    with pytest.raises(ValueError):
        paired_diff_ci([1.0, 2.0], [1.0, 2.0], ["a"])


# ---------------------------------------------------------------------------
# randomization_test
# ---------------------------------------------------------------------------

def test_randomization_test_identical_arms_p_near_one():
    a = [1.0, 2.0, 3.0, 4.0, 5.0]
    b = list(a)
    clusters = [f"c{i}" for i in range(5)]
    r = randomization_test(a, b, clusters, iters=1000, seed=1)
    assert r["observed_diff"] == 0.0
    assert r["p_value"] > 0.5
    assert math.isclose(r["p_value"], 1.0)
    assert r["n"] == 5


def test_randomization_test_large_consistent_effect_p_small():
    a = [1.0] * 20
    b = [10.0] * 20  # b >> a for all pairs; diff = +9 each
    clusters = [f"c{i}" for i in range(20)]
    r = randomization_test(a, b, clusters, iters=2000, seed=2)
    assert math.isclose(r["observed_diff"], 9.0)
    assert r["p_value"] < 0.01


def test_randomization_test_two_sided_symmetric():
    # Same-magnitude effect in either direction gives the same p (two-sided).
    a = [1.0] * 15
    b = [5.0] * 15
    clusters = [f"c{i}" for i in range(15)]
    r_pos = randomization_test(a, b, clusters, iters=2000, seed=5)
    r_neg = randomization_test(b, a, clusters, iters=2000, seed=5)  # swapped arms
    assert math.isclose(r_pos["observed_diff"], -r_neg["observed_diff"])
    assert math.isclose(r_pos["p_value"], r_neg["p_value"])


def test_randomization_test_deterministic_same_seed_observed_seed_independent():
    a = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    b = [2.0, 2.0, 5.0, 3.0, 7.0, 6.0]  # moderate mixed effect
    clusters = [f"c{i}" for i in range(6)]
    r1 = randomization_test(a, b, clusters, iters=1000, seed=11)
    r2 = randomization_test(a, b, clusters, iters=1000, seed=11)
    assert r1 == r2
    r3 = randomization_test(a, b, clusters, iters=1000, seed=22)
    assert r3["observed_diff"] == r1["observed_diff"]  # observed is seed-independent


def test_randomization_test_p_in_open_unit_interval_never_zero():
    a = [0.0] * 30
    b = [100.0] * 30  # enormous effect — no permutation reaches |observed|
    clusters = [f"c{i}" for i in range(30)]
    iters = 500
    r = randomization_test(a, b, clusters, iters=iters, seed=3)
    assert 0.0 < r["p_value"] <= 1.0
    assert r["p_value"] >= 1.0 / (iters + 1)  # +1/(iters+1) smoothing floor


# ---------------------------------------------------------------------------
# holm_bonferroni
# ---------------------------------------------------------------------------

def test_holm_bonferroni_worked_example():
    r = holm_bonferroni({"a": 0.01, "b": 0.04, "c": 0.03}, alpha=0.05)
    assert math.isclose(r["a"]["p_adjusted"], 0.03)
    assert math.isclose(r["c"]["p_adjusted"], 0.06)
    assert math.isclose(r["b"]["p_adjusted"], 0.06)
    assert r["a"]["reject"] is True
    assert r["b"]["reject"] is False
    assert r["c"]["reject"] is False
    # raw p preserved
    assert r["a"]["p"] == 0.01
    assert r["b"]["p"] == 0.04
    assert r["c"]["p"] == 0.03
    # monotonic non-decreasing adjusted p in ascending-raw-p order
    order = sorted(r, key=lambda k: r[k]["p"])
    adj = [r[k]["p_adjusted"] for k in order]
    assert all(adj[i] <= adj[i + 1] for i in range(len(adj) - 1))
    # reject set is exactly {a}
    assert {k for k, v in r.items() if v["reject"]} == {"a"}


def test_holm_bonferroni_all_tiny_rejects_all():
    r = holm_bonferroni({"a": 0.0001, "b": 0.0002, "c": 0.0003}, alpha=0.05)
    assert all(v["reject"] for v in r.values())


def test_holm_bonferroni_all_large_rejects_none():
    r = holm_bonferroni({"a": 0.5, "b": 0.6, "c": 0.9}, alpha=0.05)
    assert not any(v["reject"] for v in r.values())


def test_holm_bonferroni_m_one_adjusted_equals_p():
    r = holm_bonferroni({"a": 0.02}, alpha=0.05)
    assert math.isclose(r["a"]["p_adjusted"], 0.02)
    assert r["a"]["reject"] is True


def test_holm_bonferroni_ties_are_monotonic():
    r = holm_bonferroni({"a": 0.03, "b": 0.03, "c": 0.03}, alpha=0.05)
    # largest multiplier applies to the first slot: min(1, 3*0.03)=0.09 → all clamp up.
    for v in r.values():
        assert math.isclose(v["p_adjusted"], 0.09)
        assert v["reject"] is False
    order = sorted(r, key=lambda k: r[k]["p"])
    adj = [r[k]["p_adjusted"] for k in order]
    assert all(adj[i] <= adj[i + 1] for i in range(len(adj) - 1))


def test_holm_bonferroni_empty_returns_empty():
    assert holm_bonferroni({}) == {}


# ---------------------------------------------------------------------------
# mean_ci
# ---------------------------------------------------------------------------

def test_mean_ci_skips_nan_and_counts_n():
    values = [1.0, 2.0, float("nan"), 3.0]
    clusters = ["a", "b", "c", "d"]
    r = mean_ci(values, clusters, iters=500, seed=1)
    assert r["n"] == 3
    assert math.isclose(r["mean"], 2.0)  # (1 + 2 + 3) / 3
    assert r["lo"] <= r["mean"] <= r["hi"]


def test_mean_ci_length_mismatch_raises():
    with pytest.raises(ValueError):
        mean_ci([1.0, 2.0, 3.0], ["a", "b"])


# ---------------------------------------------------------------------------
# mcnemar_pass
# ---------------------------------------------------------------------------

def test_mcnemar_pass_delegates_known_discordant():
    a = [True, False, True, False, True]
    b = [False, True, True, False, True]
    # idx0: a pass, b fail  -> b_broke
    # idx1: a fail, b pass  -> b_fixed
    # idx2,4 concordant pass; idx3 concordant fail
    r = mcnemar_pass(a, b)
    assert r["b_broke"] == 1
    assert r["b_fixed"] == 1
    assert r["n_discordant"] == 2
    raw = mcnemar(a, b)
    assert r["p_value"] == raw.p_value


def test_mcnemar_pass_one_sided_wins_matches_raw():
    a = [False] * 5 + [True] * 5
    b = [True] * 5 + [True] * 5  # 5 fixes, 0 breaks
    r = mcnemar_pass(a, b)
    assert r["b_fixed"] == 5
    assert r["b_broke"] == 0
    assert r["n_discordant"] == 5
    raw = mcnemar(a, b)
    assert r["p_value"] == raw.p_value
