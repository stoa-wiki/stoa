"""Unit tests for the honest-benchmark pure scorers (stoa.eval.bench.scoring).

Pure Python — no DB, no LLM, no network. Determinism via explicit seeds only.
"""
import math
import random

from stoa.eval.bench.scoring import (
    answer_point_f1,
    answer_points_hit,
    citation_scores,
    clustered_bootstrap_ci,
    crag_mean,
    crag_score,
    mean_ci_str,
)


# ---------------------------------------------------------------------------
# 1) answer_point_f1 / answer_points_hit
# ---------------------------------------------------------------------------

def test_answer_point_f1_exact_point_present_is_one():
    answer = "The capital of France is Paris and it sits on the Seine."
    assert math.isclose(answer_point_f1(answer, ["capital of France is Paris"]), 1.0)


def test_answer_point_f1_absent_point_is_zero():
    answer = "The capital of France is Paris."
    assert answer_point_f1(answer, ["photosynthesis converts sunlight"]) == 0.0


def test_answer_point_f1_partial_overlap_is_between():
    answer = "Paris is a city in northern France."
    score = answer_point_f1(answer, ["Paris is the ancient Roman capital"])
    assert 0.0 < score < 1.0


def test_answer_point_f1_normalizes_case_whitespace_punctuation():
    answer = "  Water   BOILS at 100   degrees Celsius!!!  "
    # different case, extra whitespace and punctuation in the point — should still match
    assert math.isclose(answer_point_f1(answer, ["water boils, at 100 degrees celsius."]), 1.0)


def test_answer_point_f1_mean_over_multiple_points():
    answer = "The Earth orbits the Sun. Water boils at 100 degrees."
    # one point present (~1.0), one absent (~0.0) → mean ~0.5
    score = answer_point_f1(answer, ["Earth orbits the Sun", "penguins live in Antarctica"])
    assert math.isclose(score, 0.5, abs_tol=0.15)


def test_answer_point_f1_empty_points_is_nan():
    assert math.isnan(answer_point_f1("anything at all", []))


def test_answer_points_hit_requires_every_point():
    answer = "The Earth orbits the Sun. Water boils at 100 degrees Celsius."
    assert answer_points_hit(answer, ["Earth orbits the Sun", "water boils at 100 degrees Celsius"]) is True
    # one point missing → not a hit
    assert answer_points_hit(answer, ["Earth orbits the Sun", "penguins live in Antarctica"]) is False


def test_answer_points_hit_respects_threshold():
    answer = "Paris is a city in northern France."
    point = ["Paris is the ancient Roman capital of Gaul"]
    # a partial overlap below the default 0.6 threshold is not a hit
    assert answer_points_hit(answer, point, threshold=0.9) is False
    # but a permissive threshold makes it a hit
    assert answer_points_hit(answer, point, threshold=0.1) is True


def test_answer_points_hit_empty_points_is_false():
    assert answer_points_hit("anything", []) is False


# ---------------------------------------------------------------------------
# 2) crag_score / crag_mean
# ---------------------------------------------------------------------------

def test_crag_answerable_correct_is_plus_one():
    assert crag_score(
        answer="The Earth orbits the Sun.",
        points=["Earth orbits the Sun"],
        no_answer_expected=False,
        declined=False,
    ) == 1


def test_crag_answerable_declined_is_zero():
    # abstaining on an answerable question is "missing", not penalized
    assert crag_score(
        answer="I don't know.",
        points=["Earth orbits the Sun"],
        no_answer_expected=False,
        declined=True,
    ) == 0


def test_crag_answerable_wrong_is_minus_one():
    # confidently answered but the required point is absent → hallucination penalty
    assert crag_score(
        answer="The Earth is the center of the universe.",
        points=["Earth orbits the Sun"],
        no_answer_expected=False,
        declined=False,
    ) == -1


def test_crag_unanswerable_declined_is_plus_one():
    # correct abstention on an unanswerable question
    assert crag_score(
        answer="I don't have enough information.",
        points=[],
        no_answer_expected=True,
        declined=True,
    ) == 1


def test_crag_unanswerable_answered_is_minus_one():
    # answering an unanswerable question → penalized regardless of content
    assert crag_score(
        answer="The answer is 42.",
        points=[],
        no_answer_expected=True,
        declined=False,
    ) == -1


def test_crag_mean_averages_scores():
    assert math.isclose(crag_mean([1, 0, -1, 1]), 0.25)


def test_crag_mean_empty_is_nan():
    assert math.isnan(crag_mean([]))


# ---------------------------------------------------------------------------
# 3) citation_scores
# ---------------------------------------------------------------------------

def test_citation_scores_perfect():
    s = citation_scores(["a.md", "b.md"], ["a.md", "b.md"])
    assert s == {"precision": 1.0, "coverage": 1.0}


def test_citation_scores_partial_precision_and_coverage():
    # cited {a, b, c}; gold {a, b, d}; intersection {a, b}
    s = citation_scores(["a.md", "b.md", "c.md"], ["a.md", "b.md", "d.md"])
    assert math.isclose(s["precision"], 2 / 3)   # 2 of 3 cited are gold
    assert math.isclose(s["coverage"], 2 / 3)    # 2 of 3 gold are cited


def test_citation_scores_case_insensitive_and_dedupes():
    # different case + a duplicate citation → matched and counted once
    s = citation_scores(["A.MD", "a.md", "B.md"], ["a.md", "b.md"])
    assert s == {"precision": 1.0, "coverage": 1.0}


def test_citation_scores_no_citations_precision_zero():
    s = citation_scores([], ["a.md"])
    assert s["precision"] == 0.0
    assert s["coverage"] == 0.0


def test_citation_scores_no_gold_coverage_zero():
    s = citation_scores(["a.md"], [])
    assert s["coverage"] == 0.0
    assert s["precision"] == 0.0   # nothing cited is gold when there is no gold


# ---------------------------------------------------------------------------
# 4) clustered_bootstrap_ci / mean_ci_str
# ---------------------------------------------------------------------------

def _percentile(sorted_vals, pct):
    """Linear-interpolated percentile (numpy-'linear' equivalent) — a local reference
    implementation for the naive-bootstrap comparison helper below."""
    if not sorted_vals:
        return math.nan
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = (pct / 100) * (len(sorted_vals) - 1)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return sorted_vals[int(rank)]
    frac = rank - lo
    return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac


def _naive_bootstrap_ci(values, *, n=2000, rng_seed=12345, alpha=0.05):
    """Reference NAIVE (per-row) bootstrap: resample individual rows with replacement. Used only to
    prove the clustered CI is WIDER when between-cluster variance dominates."""
    rng = random.Random(rng_seed)
    N = len(values)
    means = []
    for _ in range(n):
        means.append(sum(values[rng.randrange(N)] for _ in range(N)) / N)
    means.sort()
    return (_percentile(means, alpha / 2 * 100), _percentile(means, (1 - alpha / 2) * 100))


def test_clustered_ci_all_equal_collapses_to_point():
    values = [0.7] * 12
    clusters = [0, 0, 0, 1, 1, 1, 2, 2, 2, 3, 3, 3]
    mean, lo, hi = clustered_bootstrap_ci(values, clusters)
    assert math.isclose(mean, 0.7)
    assert math.isclose(lo, 0.7)
    assert math.isclose(hi, 0.7)


def test_clustered_ci_is_deterministic_for_same_seed():
    # cluster means differ (0.15, 0.925, 0.45, 0.725) so resampling clusters yields real spread.
    values = [0.1, 0.2, 0.9, 0.95, 0.5, 0.4, 0.7, 0.75]
    clusters = [0, 0, 1, 1, 2, 2, 3, 3]
    a = clustered_bootstrap_ci(values, clusters, rng_seed=999)
    b = clustered_bootstrap_ci(values, clusters, rng_seed=999)
    assert a == b                                   # same seed → byte-identical CI
    mean, lo, hi = a
    assert lo < mean < hi                           # a genuine, non-degenerate interval
    assert math.isclose(mean, sum(values) / len(values))  # point estimate = data mean


def test_clustered_ci_wider_than_naive_when_between_cluster_variance_high():
    # 4 clusters: two are all-0.0, two are all-1.0 — ZERO within-cluster variance, MAX between.
    # Naive per-row resampling concentrates tightly around 0.5; resampling whole CLUSTERS swings
    # between 0 and 1, so the honest (clustered) interval must be much wider.
    values = [0.0] * 10 + [0.0] * 10 + [1.0] * 10 + [1.0] * 10
    clusters = [0] * 10 + [1] * 10 + [2] * 10 + [3] * 10
    mean, lo, hi = clustered_bootstrap_ci(values, clusters, rng_seed=12345)
    naive_lo, naive_hi = _naive_bootstrap_ci(values, rng_seed=12345)
    assert math.isclose(mean, 0.5)
    assert (hi - lo) > (naive_hi - naive_lo)
    # and the effect is dramatic, not marginal, in this constructed case
    assert (hi - lo) > 3 * (naive_hi - naive_lo)


def test_clustered_ci_drops_nan_values():
    # NaN rows are skipped (like the harness) — the result matches the same data without them.
    values = [0.2, float("nan"), 0.8, 0.4, float("nan"), 0.6]
    clusters = [0, 0, 1, 1, 2, 2]
    clean_values = [0.2, 0.8, 0.4, 0.6]
    clean_clusters = [0, 1, 1, 2]
    got = clustered_bootstrap_ci(values, clusters, rng_seed=42)
    want = clustered_bootstrap_ci(clean_values, clean_clusters, rng_seed=42)
    assert got == want


def test_clustered_ci_all_nan_is_nan_triple():
    mean, lo, hi = clustered_bootstrap_ci([float("nan"), float("nan")], [0, 1])
    assert math.isnan(mean) and math.isnan(lo) and math.isnan(hi)


def test_mean_ci_str_formats_two_decimals():
    assert mean_ci_str(0.618, 0.55, 0.69) == "0.62 [0.55, 0.69]"


def test_mean_ci_str_nan_is_na():
    assert mean_ci_str(float("nan"), float("nan"), float("nan")) == "n/a"
    # any NaN component degrades gracefully to n/a
    assert mean_ci_str(0.5, float("nan"), 0.7) == "n/a"
