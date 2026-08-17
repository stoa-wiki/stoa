"""Pure-Python scorers for the honest retrieval benchmark — no DB, no LLM, no network.

Everything here is deterministic (explicit RNG seeds only) and side-effect-free, so a bucket's
score is reproducible from its recorded inputs. Four families live here:

* ``answer_point_f1`` / ``answer_points_hit`` — token-level F1 of required answer points against
  their best-matching window in a free-text answer (an LLM-judge-free correctness signal).
* ``crag_score`` / ``crag_mean`` — the CRAG hallucination-penalized score (rewards abstention on
  unanswerable questions; penalizes confident wrong answers).
* ``citation_scores`` — precision + coverage of cited sources vs the gold source set.
* ``clustered_bootstrap_ci`` / ``mean_ci_str`` — a CLUSTER bootstrap CI (resamples whole clusters,
  not rows) so correlated same-document rows don't produce a falsely-tight interval.

Text normalization reuses the spirit of ``stoa.eval.metrics._normalize`` (casefold +
whitespace-collapse); on top of that the F1 scorers strip punctuation so a point matches regardless
of trailing commas/periods.
"""
from __future__ import annotations

import math
import random
import re
from collections import Counter

from stoa.eval.metrics import _normalize

# Word tokens after normalization: strips punctuation and splits on any non-word run. Applied to an
# already casefolded + whitespace-collapsed string, so "Paris, France." → ["paris", "france"].
_WORD_RE = re.compile(r"\w+")


def _tokens(text: str) -> list[str]:
    """Normalized word tokens: casefold + whitespace-collapse (via ``_normalize``) then strip
    punctuation. Pure; empty/None text → []."""
    return _WORD_RE.findall(_normalize(text))


def _token_f1(pred: list[str], gold: list[str]) -> float:
    """SQuAD-style multiset token F1 between two token lists (0.0 when either is empty or there is
    no overlap). Multiplicity counts: repeated tokens must be matched in kind and count."""
    if not pred or not gold:
        return 0.0
    common = Counter(pred) & Counter(gold)
    num_same = sum(common.values())
    if num_same == 0:
        return 0.0
    precision = num_same / len(pred)
    recall = num_same / len(gold)
    return 2 * precision * recall / (precision + recall)


def _best_window_f1(answer_tokens: list[str], point_tokens: list[str]) -> float:
    """Max token-F1 between the point and any length-``len(point)`` window of the answer.

    Sliding a window the size of the point means an answer that contains the point verbatim yields
    a window with F1 == 1.0, while surrounding context can't dilute the best match. Returns NaN when
    the point has no tokens (undefined — dropped from the mean), 0.0 when the answer is empty.
    """
    m = len(point_tokens)
    if m == 0:
        return math.nan
    if not answer_tokens:
        return 0.0
    if len(answer_tokens) <= m:
        return _token_f1(answer_tokens, point_tokens)
    best = 0.0
    for i in range(len(answer_tokens) - m + 1):
        best = max(best, _token_f1(answer_tokens[i:i + m], point_tokens))
    return best


def answer_point_f1(answer: str, points: list[str]) -> float:
    """Mean over ``points`` of token-level F1 between each point and its best-matching window in
    ``answer`` (both normalized: casefold + whitespace-collapse + punctuation-strip).

    An exact point present → ~1.0; an absent/wrong point → ~0.0; partial overlap → in between.
    Empty ``points`` (or points that are all punctuation/whitespace) → NaN — the metric is undefined
    there, and the runner skips NaN when aggregating.
    """
    if not points:
        return math.nan
    answer_tokens = _tokens(answer)
    scores = [_best_window_f1(answer_tokens, _tokens(p)) for p in points]
    scores = [s for s in scores if not math.isnan(s)]
    if not scores:
        return math.nan
    return sum(scores) / len(scores)


def answer_points_hit(answer: str, points: list[str], threshold: float = 0.6) -> bool:
    """True iff EVERY point's own best-window F1 is >= ``threshold`` (not the mean — each required
    point must be individually covered). Empty ``points`` → False: with no criteria there is no
    verified hit (used by ``crag_score`` to judge answerable-correctness conservatively)."""
    if not points:
        return False
    answer_tokens = _tokens(answer)
    return all(
        (not math.isnan(f)) and f >= threshold
        for f in (_best_window_f1(answer_tokens, _tokens(p)) for p in points)
    )


def crag_score(*, answer: str, points: list[str], no_answer_expected: bool,
               declined: bool) -> int:
    """CRAG hallucination-penalized score for one query (in {-1, 0, +1}).

    Rewards abstention on unanswerable questions and punishes confident wrong answers, so an arm
    can't game the score by always answering:

    * answerable + correct (points hit)          → +1
    * answerable + declined                       →  0  (missing, not penalized)
    * answerable + wrong (not hit, not declined)  → -1  (hallucination)
    * unanswerable + declined                     → +1  (correct abstention)
    * unanswerable + answered                     → -1  (hallucination)

    "Correct" for answerable questions means EVERY required point is covered
    (``answer_points_hit``); ``points`` is ignored for unanswerable questions.
    """
    if no_answer_expected:
        return 1 if declined else -1
    if declined:
        return 0
    return 1 if answer_points_hit(answer, points) else -1


def crag_mean(scores: list[int]) -> float:
    """Mean CRAG score over a set of queries (the bucket/arm summary). Empty → NaN."""
    if not scores:
        return math.nan
    return sum(scores) / len(scores)


def citation_scores(cited_sources: list[str], gold_sources: list[str]) -> dict:
    """Precision + coverage of an answer's cited sources against the gold source set.

    * ``precision`` = |cited ∩ gold| / |cited|  — how much of what was cited is actually relevant
      (0.0 when nothing was cited).
    * ``coverage``  = |cited ∩ gold| / |gold|   — how much of the relevant set was cited
      (0.0 when there is no gold).

    Matching is case-insensitive (filenames) and both sides are de-duplicated, so citing the same
    source twice — or in a different case — counts once. Returns ``{"precision": .., "coverage": ..}``.
    """
    cited = {n for n in (_norm_name(c) for c in cited_sources) if n}
    gold = {n for n in (_norm_name(g) for g in gold_sources) if n}
    inter = len(cited & gold)
    precision = inter / len(cited) if cited else 0.0
    coverage = inter / len(gold) if gold else 0.0
    return {"precision": precision, "coverage": coverage}


def _norm_name(name: str) -> str:
    """Case-insensitive filename key: strip surrounding whitespace + casefold. Pure; None → ""."""
    return (name or "").strip().casefold()


def _is_nan(v) -> bool:
    """True iff ``v`` is a float NaN (ints/strings/None → False, never raises)."""
    return isinstance(v, float) and math.isnan(v)


def _percentile(sorted_vals: list[float], pct: float) -> float:
    """Linear-interpolated percentile over an ALREADY-SORTED list (numpy 'linear' method).
    ``pct`` in [0, 100]. Empty → NaN; single element → that element."""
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


def clustered_bootstrap_ci(values: list[float], cluster_ids: list, *, n: int = 2000,
                           rng_seed: int = 12345, alpha: float = 0.05
                           ) -> tuple[float, float, float]:
    """Cluster (block) bootstrap confidence interval for the mean of ``values``.

    Returns ``(mean, lo, hi)`` where ``mean`` is the point estimate over the observed (non-NaN)
    rows and ``[lo, hi]`` is the ``(alpha/2, 1-alpha/2)`` percentile interval of the bootstrap
    distribution.

    CRITICAL — the whole point of this function: rows are correlated within a cluster (e.g. many
    questions drawn from the SAME document), so resampling individual ROWS understates uncertainty
    and yields a falsely-tight interval. Instead we resample whole CLUSTERS with replacement: draw
    K clusters (K = number of distinct clusters) with replacement, take ALL rows of each drawn
    cluster, recompute the mean, and repeat ``n`` times. High between-cluster variance therefore
    widens the interval, as it should.

    Determinism: uses ``random.Random(rng_seed)`` only — same inputs + seed → identical output.
    NaN values (and their cluster ids) are dropped before anything else, mirroring how the harness
    skips undefined per-query scores. All-NaN / empty input → ``(nan, nan, nan)``.
    """
    if len(values) != len(cluster_ids):
        raise ValueError("values and cluster_ids must align (same length, same order)")

    # Drop NaN rows (and their cluster ids) up front — undefined scores don't participate.
    clean: list[tuple[float, object]] = [
        (float(v), c) for v, c in zip(values, cluster_ids) if not _is_nan(v)
    ]
    if not clean:
        return (math.nan, math.nan, math.nan)

    point_mean = sum(v for v, _ in clean) / len(clean)

    # Group row values by cluster id, preserving first-seen order for stable, seed-only determinism.
    groups: dict[object, list[float]] = {}
    order: list[object] = []
    for v, c in clean:
        if c not in groups:
            groups[c] = []
            order.append(c)
        groups[c].append(v)

    k = len(order)
    rng = random.Random(rng_seed)
    boot_means: list[float] = []
    for _ in range(n):
        total = 0.0
        count = 0
        for _ in range(k):
            rows = groups[order[rng.randrange(k)]]
            total += sum(rows)
            count += len(rows)
        # count is always > 0 here (every group is non-empty), but guard defensively.
        if count:
            boot_means.append(total / count)

    boot_means.sort()
    lo = _percentile(boot_means, alpha / 2 * 100)
    hi = _percentile(boot_means, (1 - alpha / 2) * 100)
    return (point_mean, lo, hi)


def mean_ci_str(mean: float, lo: float, hi: float) -> str:
    """Human-readable mean + CI, e.g. ``"0.62 [0.55, 0.69]"`` (2 decimals). Any NaN component
    degrades to ``"n/a"`` (an undefined metric has no meaningful interval to print)."""
    if _is_nan(mean) or _is_nan(lo) or _is_nan(hi):
        return "n/a"
    return f"{mean:.2f} [{lo:.2f}, {hi:.2f}]"
