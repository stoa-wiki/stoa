"""Statistical-significance layer for the honest, public-dataset retrieval benchmark.

Puts defensible confidence intervals + paired significance on system-vs-baseline
comparisons of per-query metrics (recall@k, nDCG, MRR, EM, F1, support-F1, truthfulness).
Everything here is PURE — no DB, no LLM, no network — and deterministic: every randomized
function takes an explicit integer ``seed`` and uses ``random.Random(seed)`` only (the repo
forbids unseeded randomness). Stdlib only; no numpy/scipy.

Two building blocks are REUSED, never re-implemented:

* ``scoring.clustered_bootstrap_ci`` — the cluster (block) bootstrap that resamples whole
  clusters (not rows), so correlated same-document rows can't produce a falsely-tight
  interval. ``mean_ci`` and ``paired_diff_ci`` are thin adapters over it.
* ``metrics.mcnemar`` — the exact (binomial) two-sided McNemar test for paired binary
  pass/fail outcomes. ``mcnemar_pass`` is a thin dict adapter over it.

The one genuinely new statistic here is ``randomization_test`` — a two-sided paired
permutation (randomization) test in the Smucker/Allan/Carterette (CIKM'07) style — plus
``holm_bonferroni`` for multiple-comparison correction across a family of metrics.
"""
from __future__ import annotations

import math
import random

from stoa.eval.bench.scoring import clustered_bootstrap_ci
from stoa.eval.metrics import mcnemar


def _is_nan(v) -> bool:
    """True iff ``v`` is a float NaN (ints/strings/None → False, never raises)."""
    return isinstance(v, float) and math.isnan(v)


def _paired_diffs(a_values: list[float], b_values: list[float]) -> list[float]:
    """Per-item ``b - a``. NaN in either operand propagates to a NaN diff (dropped
    downstream), so a pair is dropped iff EITHER value is undefined."""
    return [b - a for a, b in zip(a_values, b_values)]


def paired_diff_ci(a_values: list[float], b_values: list[float], cluster_ids: list[str], *,
                   iters: int = 10000, alpha: float = 0.05, seed: int = 12345) -> dict:
    """Clustered-bootstrap CI for the mean per-item difference ``mean(b - a)``.

    ``b`` is the variant/stoa arm, ``a`` the baseline, so a POSITIVE ``mean_diff`` favors the
    variant. Resamples whole CLUSTERS (via the reused ``clustered_bootstrap_ci``): draw K
    clusters (K = number of distinct ids) with replacement, recompute the mean difference over
    all items in the drawn clusters, and take the ``alpha/2`` & ``1-alpha/2`` percentiles.

    Item pairs where EITHER value is NaN are skipped (the diff is NaN and the bootstrap drops
    it). ``n`` is the count of surviving (non-NaN) pairs. Requires the three inputs to align.
    Returns ``{"mean_diff", "lo", "hi", "n"}``; all-NaN/empty → NaN components with ``n == 0``.
    """
    if not (len(a_values) == len(b_values) == len(cluster_ids)):
        raise ValueError("a_values, b_values and cluster_ids must align (same length, order)")
    diffs = _paired_diffs(a_values, b_values)
    n = sum(1 for d in diffs if not _is_nan(d))
    mean_diff, lo, hi = clustered_bootstrap_ci(
        diffs, cluster_ids, n=iters, rng_seed=seed, alpha=alpha
    )
    return {"mean_diff": mean_diff, "lo": lo, "hi": hi, "n": n}


def randomization_test(a_values: list[float], b_values: list[float], cluster_ids: list[str], *,
                       iters: int = 10000, seed: int = 12345) -> dict:
    """Two-sided paired permutation (randomization) test — Smucker/Allan/Carterette (CIKM'07).

    Statistic = ``mean(b - a)`` over the valid (non-NaN) pairs. For each of ``iters``
    iterations, independently flip the SIGN of each pair's difference with probability 0.5
    (equivalent to randomly swapping ``a_i``/``b_i`` between arms) and recompute the mean.
    The p-value uses the standard +1 smoothing so it is never exactly 0::

        p = (#{ |permuted_mean| >= |observed_mean| } + 1) / (iters + 1)

    The sign flip is per-PAIR (per query), matching the classic IR test; ``cluster_ids`` is
    accepted for API symmetry with ``paired_diff_ci`` (and length-validated) but does not
    affect the permutation. NaN pairs are skipped. Returns ``{"observed_diff", "p_value", "n"}``;
    with zero valid pairs, ``observed_diff``/``p_value`` are NaN and ``n == 0``.
    """
    if not (len(a_values) == len(b_values) == len(cluster_ids)):
        raise ValueError("a_values, b_values and cluster_ids must align (same length, order)")
    valid = [d for d in _paired_diffs(a_values, b_values) if not _is_nan(d)]
    n = len(valid)
    if n == 0:
        return {"observed_diff": math.nan, "p_value": math.nan, "n": 0}

    observed = sum(valid) / n
    abs_obs = abs(observed)
    # Tiny slack absorbs float rounding so a permutation that mathematically equals the
    # observed statistic still counts (matters for the all-zero / degenerate cases).
    threshold = abs_obs - 1e-12

    rng = random.Random(seed)
    at_least_as_extreme = 0
    for _ in range(iters):
        total = 0.0
        for d in valid:
            total += d if rng.random() < 0.5 else -d
        if abs(total / n) >= threshold:
            at_least_as_extreme += 1

    p_value = (at_least_as_extreme + 1) / (iters + 1)
    return {"observed_diff": observed, "p_value": p_value, "n": n}


def holm_bonferroni(pvalues: dict[str, float], *, alpha: float = 0.05) -> dict[str, dict]:
    """Holm–Bonferroni step-down correction over a family of p-values.

    Sort the ``m`` p-values ascending; the ``j``-th smallest (0-indexed) gets
    ``min(1, (m - j) * p_(j))``, then adjusted p-values are made monotonic non-decreasing by
    taking a running maximum down the sorted order. A hypothesis is rejected iff its adjusted
    p-value is ``<= alpha``. Ties keep their input order (stable sort). Empty input → ``{}``.

    Returns a dict keyed like the input, each value ``{"p", "p_adjusted", "reject"}``.
    """
    m = len(pvalues)
    if m == 0:
        return {}

    ordered = sorted(pvalues.items(), key=lambda kv: kv[1])  # ascending by p; stable on ties
    result: dict[str, dict] = {}
    running_max = 0.0
    for j, (key, p) in enumerate(ordered):
        adjusted = min(1.0, (m - j) * p)
        running_max = max(running_max, adjusted)  # enforce monotone non-decreasing
        result[key] = {"p": p, "p_adjusted": running_max, "reject": running_max <= alpha}
    return result


def mean_ci(values: list[float], cluster_ids: list[str], *, alpha: float = 0.05,
            iters: int = 10000, seed: int = 12345) -> dict:
    """Clustered-bootstrap CI for the mean of ``values`` — thin adapter over the reused
    ``scoring.clustered_bootstrap_ci`` (which resamples whole clusters and drops NaN rows).

    ``n`` is the count of non-NaN values. Requires ``values`` and ``cluster_ids`` to align.
    Returns ``{"mean", "lo", "hi", "n"}``; all-NaN/empty → NaN components with ``n == 0``.
    """
    mean, lo, hi = clustered_bootstrap_ci(
        values, cluster_ids, n=iters, rng_seed=seed, alpha=alpha
    )  # raises ValueError on length mismatch
    n = sum(1 for v in values if not _is_nan(v))
    return {"mean": mean, "lo": lo, "hi": hi, "n": n}


def mcnemar_pass(a_pass: list[bool], b_pass: list[bool]) -> dict:
    """Exact two-sided McNemar test on paired pass/fail outcomes — thin dict adapter over the
    reused ``metrics.mcnemar``. ``b_fixed`` = queries the baseline (a) failed but the variant
    (b) passed; ``b_broke`` = the reverse. Returns
    ``{"b_fixed", "b_broke", "n_discordant", "p_value"}``.
    """
    res = mcnemar(a_pass, b_pass)
    return {
        "b_fixed": res.b_fixed,
        "b_broke": res.b_broke,
        "n_discordant": res.n_discordant,
        "p_value": res.p_value,
    }
