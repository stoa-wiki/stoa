"""Per-bucket REPORT / aggregation layer for the honest retrieval benchmark.

Pure functions only — no DB, no LLM, no network, no git, no wall-clock, no unseeded randomness.
Given a flat stream of per-(query, arm) ``BenchRow`` results (produced elsewhere by the runner), this
module:

* buckets a query by its id prefix (``bucket_of``);
* aggregates rows within a bucket into NaN-skipping metric means + a clustered 95% CI for the two
  headline metrics (``aggregate_by_bucket``);
* assembles a full per-arm/per-bucket report plus a paired stoa-vs-naive McNemar comparison per
  bucket (``build_report``);
* renders that report as Markdown (``render_bench_markdown``) or a JSON-safe dict (``to_json``).

It reuses the already-committed pure scorers (``scoring.clustered_bootstrap_ci`` / ``mean_ci_str``)
and the ranking metrics' McNemar test (``metrics.mcnemar``); it imports nothing from
``stoa.retrieval`` / ``stoa.ingest``. ``BenchRow`` is the shared contract with the runner — its field
names/types are fixed and MUST NOT change here.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from stoa.eval.bench.scoring import clustered_bootstrap_ci, mean_ci_str
from stoa.eval.metrics import mcnemar


@dataclass
class BenchRow:
    """One scored (query, arm) result — the shared row contract with the benchmark runner.

    Retrieval metrics (``all_recall`` … ``mrr``) are NaN for the ``closed_book`` arm (no retrieval);
    ``answer_point_f1`` is NaN when the metric is undefined (e.g. no required points). ``answer_hit``
    means every required point was covered for an answerable query, or a correct decline for an
    unanswerable one. ``crag`` is the hallucination-penalized {-1, 0, +1} score. NaN is the sentinel
    for "not applicable" throughout — aggregation skips it.
    """

    query_id: str
    bucket: str                 # e.g. "multi_hop" (from bucket_of)
    arm: str                    # "closed_book" | "naive" | "stoa"
    no_answer_expected: bool = False
    answer_point_f1: float = float("nan")   # nan when N/A
    answer_hit: bool = False                 # all required points hit, or correct-decline for unanswerable
    crag: int = 0                            # -1 / 0 / +1
    declined: bool = False
    all_recall: float = float("nan")         # nan for closed_book (no retrieval)
    passage_recall: float = float("nan")
    ndcg: float = float("nan")
    mrr: float = float("nan")
    citation_precision: float = float("nan")
    citation_coverage: float = float("nan")
    wall_ms: float = float("nan")
    output_tokens: float = float("nan")
    llm_calls: float = float("nan")
    primary_gold_source: str = ""            # cluster id for CIs ("" if none)
    error: str = ""


# Numeric metric fields averaged per bucket. ``crag`` is an int on the row but participates as a
# numeric mean (and, with answer_point_f1, gets a clustered CI). answer_hit/declined are booleans
# used for the paired McNemar predicate, not summed here.
_NUMERIC_METRICS: tuple[str, ...] = (
    "answer_point_f1",
    "crag",
    "all_recall",
    "passage_recall",
    "ndcg",
    "mrr",
    "citation_precision",
    "citation_coverage",
    "wall_ms",
    "output_tokens",
    "llm_calls",
)

# Metrics that additionally get a clustered 95% CI stored under ``"<name>_ci"``.
_HEADLINE_METRICS: tuple[str, ...] = ("answer_point_f1", "crag")

# Canonical presentation orderings (unknown keys are appended, sorted, after these).
_ARM_ORDER: tuple[str, ...] = ("closed_book", "naive", "stoa")
_BUCKET_ORDER: tuple[str, ...] = (
    "multi_hop",
    "alias",
    "temporal",
    "hard_negative",
    "unanswerable",
    "control",
    "other",
)

# Query-id prefix → bucket name. Order matters only in that these are exact prefixes.
_BUCKET_PREFIXES: tuple[tuple[str, str], ...] = (
    ("mh-", "multi_hop"),
    ("alias-", "alias"),
    ("temp-", "temporal"),
    ("hn-", "hard_negative"),
    ("noans-", "unanswerable"),
    ("ctrl-", "control"),
)


def bucket_of(query_id: str) -> str:
    """Map a query id to its bucket by prefix.

    ``mh-`` → "multi_hop", ``alias-`` → "alias", ``temp-`` → "temporal", ``hn-`` → "hard_negative",
    ``noans-`` → "unanswerable", ``ctrl-`` → "control"; anything else (including "") → "other".
    """
    qid = query_id or ""
    for prefix, bucket in _BUCKET_PREFIXES:
        if qid.startswith(prefix):
            return bucket
    return "other"


def _is_nan(v: object) -> bool:
    """True iff ``v`` is a float NaN (ints/bools/strings/None → False, never raises)."""
    return isinstance(v, float) and math.isnan(v)


def _nan_skipping_mean(values: list) -> float:
    """Mean of ``values`` with NaN entries dropped. All-NaN / empty → NaN (undefined)."""
    clean = [float(v) for v in values if not _is_nan(v)]
    if not clean:
        return math.nan
    return sum(clean) / len(clean)


def aggregate_by_bucket(rows: list[BenchRow]) -> dict[str, dict]:
    """Group ``rows`` by ``bucket`` and summarize each bucket.

    Returns ``{bucket: aggregate}`` where each ``aggregate`` holds:

    * ``"n"`` — row count in the bucket;
    * one NaN-skipping mean per numeric metric (keyed by the field name), so a NaN row is excluded
      from that metric's mean but still counted in ``n`` (a bucket with one NaN + one 1.0 → mean 1.0);
      a metric that is NaN for every row → NaN;
    * ``"answer_point_f1_ci"`` and ``"crag_ci"`` — a clustered 95% CI ``{"mean", "lo", "hi"}`` for
      each headline metric, using ``primary_gold_source`` (falling back to ``query_id``) as the
      bootstrap cluster id so correlated same-source rows don't yield a falsely-tight interval.

    Buckets appear in first-seen order; an empty ``rows`` list → ``{}``.
    """
    grouped: dict[str, list[BenchRow]] = {}
    order: list[str] = []
    for r in rows:
        if r.bucket not in grouped:
            grouped[r.bucket] = []
            order.append(r.bucket)
        grouped[r.bucket].append(r)

    result: dict[str, dict] = {}
    for bucket in order:
        bucket_rows = grouped[bucket]
        agg: dict = {"n": len(bucket_rows)}
        for metric in _NUMERIC_METRICS:
            agg[metric] = _nan_skipping_mean([getattr(r, metric) for r in bucket_rows])

        cluster_ids = [r.primary_gold_source or r.query_id for r in bucket_rows]
        for metric in _HEADLINE_METRICS:
            values = [float(getattr(r, metric)) for r in bucket_rows]
            mean, lo, hi = clustered_bootstrap_ci(values, cluster_ids)
            agg[f"{metric}_ci"] = {"mean": mean, "lo": lo, "hi": hi}

        result[bucket] = agg
    return result


@dataclass
class ArmBucketReport:
    """One arm's per-bucket aggregates: ``buckets`` maps bucket name → the aggregate dict returned by
    :func:`aggregate_by_bucket`."""

    arm: str
    buckets: dict[str, dict] = field(default_factory=dict)


@dataclass
class BucketComparison:
    """A paired stoa-vs-naive McNemar result for one bucket (naive = baseline A, stoa = variant B).

    ``b_fixed`` = queries naive failed but stoa passed; ``b_broke`` = queries naive passed but stoa
    failed; ``p_value`` = exact two-sided McNemar p (1.0 when there are no discordant pairs).
    """

    bucket: str
    b_fixed: int
    b_broke: int
    n_discordant: int
    p_value: float


@dataclass
class BenchReport:
    """The assembled report: per-arm aggregates plus per-bucket stoa-vs-naive comparisons.

    ``arms`` maps arm name → :class:`ArmBucketReport`; ``comparisons`` maps bucket name →
    :class:`BucketComparison` (present only for buckets that appear in BOTH the naive and stoa arms).
    """

    arms: dict[str, ArmBucketReport] = field(default_factory=dict)
    comparisons: dict[str, BucketComparison] = field(default_factory=dict)


def _pass_predicate(row: BenchRow) -> bool:
    """Whether a row counts as a "pass" for the paired comparison: ``declined`` for an unanswerable
    query (a correct abstention), else ``answer_hit`` (every required point covered)."""
    return bool(row.declined) if row.no_answer_expected else bool(row.answer_hit)


def _order_keys(keys, canonical: tuple[str, ...]) -> list[str]:
    """Canonical members present (in canonical order), then any extras sorted alphabetically."""
    present = set(keys)
    ordered = [k for k in canonical if k in present]
    extras = sorted(k for k in present if k not in canonical)
    return ordered + extras


def _paired_comparison(bucket: str, naive_rows: list[BenchRow],
                       stoa_rows: list[BenchRow]) -> BucketComparison:
    """Align this bucket's naive and stoa rows by ``query_id`` and run McNemar on the pass predicate.

    Only queries present in BOTH arms are paired (aligned in sorted-query-id order for determinism).
    """
    naive_by_q = {r.query_id: r for r in naive_rows if r.bucket == bucket}
    stoa_by_q = {r.query_id: r for r in stoa_rows if r.bucket == bucket}
    common = sorted(set(naive_by_q) & set(stoa_by_q))
    naive_pass = [_pass_predicate(naive_by_q[q]) for q in common]
    stoa_pass = [_pass_predicate(stoa_by_q[q]) for q in common]
    res = mcnemar(naive_pass, stoa_pass)
    return BucketComparison(
        bucket=bucket,
        b_fixed=res.b_fixed,
        b_broke=res.b_broke,
        n_discordant=res.n_discordant,
        p_value=res.p_value,
    )


def build_report(rows_by_arm: dict[str, list[BenchRow]]) -> BenchReport:
    """Assemble a :class:`BenchReport` from ``{arm: rows}``.

    Aggregates every arm's rows per bucket, then — for each bucket present in both the ``naive`` and
    ``stoa`` arms — computes the paired stoa-vs-naive McNemar comparison. If either arm is absent
    there are no comparisons.
    """
    arms = {
        arm: ArmBucketReport(arm=arm, buckets=aggregate_by_bucket(rows))
        for arm, rows in rows_by_arm.items()
    }

    comparisons: dict[str, BucketComparison] = {}
    naive_rows = rows_by_arm.get("naive", [])
    stoa_rows = rows_by_arm.get("stoa", [])
    shared_buckets = {r.bucket for r in naive_rows} & {r.bucket for r in stoa_rows}
    for bucket in _order_keys(shared_buckets, _BUCKET_ORDER):
        comparisons[bucket] = _paired_comparison(bucket, naive_rows, stoa_rows)

    return BenchReport(arms=arms, comparisons=comparisons)


def _fmt_num(value) -> str:
    """Two-decimal float, or "n/a" for a NaN/undefined value."""
    return "n/a" if _is_nan(value) else f"{float(value):.2f}"


def render_bench_markdown(report: BenchReport) -> str:
    """Render ``report`` as Markdown: one section per bucket with a column per arm.

    Each bucket shows two metric rows — ``answer_point_f1`` as ``mean_ci_str`` (mean + clustered CI)
    and ``crag`` as the mean — followed by a "stoa vs naive (McNemar)" line reporting ``b_fixed`` /
    ``b_broke`` and the p-value. Arms and buckets are laid out in canonical order.
    """
    arms = _order_keys(report.arms.keys(), _ARM_ORDER)
    all_buckets: set[str] = set()
    for arm_report in report.arms.values():
        all_buckets |= set(arm_report.buckets)

    lines: list[str] = ["# Honest benchmark — per-bucket report", ""]
    for bucket in _order_keys(all_buckets, _BUCKET_ORDER):
        lines.append(f"## Bucket: {bucket}")
        lines.append("")
        lines.append("| metric | " + " | ".join(arms) + " |")
        lines.append("|" + "---|" * (len(arms) + 1))

        f1_cells: list[str] = []
        crag_cells: list[str] = []
        for arm in arms:
            agg = report.arms[arm].buckets.get(bucket)
            if agg and "answer_point_f1_ci" in agg:
                ci = agg["answer_point_f1_ci"]
                f1_cells.append(mean_ci_str(ci["mean"], ci["lo"], ci["hi"]))
            else:
                f1_cells.append("n/a")
            crag_cells.append(_fmt_num(agg["crag"]) if agg and "crag" in agg else "n/a")

        lines.append("| answer_point_f1 | " + " | ".join(f1_cells) + " |")
        lines.append("| crag (mean) | " + " | ".join(crag_cells) + " |")
        lines.append("")

        comp = report.comparisons.get(bucket)
        if comp is not None:
            lines.append(
                f"stoa vs naive (McNemar): b_fixed={comp.b_fixed}, "
                f"b_broke={comp.b_broke}, p={comp.p_value:.3f}"
            )
        else:
            lines.append("stoa vs naive (McNemar): n/a (no paired rows)")
        lines.append("")

    return "\n".join(lines)


def _json_safe(obj):
    """Recursively convert ``obj`` to a JSON-safe form, mapping NaN floats → ``None`` (JSON null).

    Keeps the JSON valid under ``json.dumps(..., allow_nan=False)`` — NaN is the "not applicable"
    sentinel everywhere in this layer, and null is its unambiguous JSON spelling.
    """
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, float) and math.isnan(obj):
        return None
    return obj


def to_json(report: BenchReport) -> dict:
    """Convert ``report`` to a JSON-serializable dict (no dataclasses, no NaN).

    Shape::

        {
          "arms": {arm: {"arm": arm, "buckets": {bucket: <aggregate, NaN→null>}}},
          "comparisons": {bucket: {"bucket", "b_fixed", "b_broke", "n_discordant", "p_value"}},
        }

    All NaN means/CI components become ``null``, so ``json.dumps(to_json(report), allow_nan=False)``
    succeeds.
    """
    return {
        "arms": {
            arm: {"arm": ar.arm, "buckets": _json_safe(ar.buckets)}
            for arm, ar in report.arms.items()
        },
        "comparisons": {
            bucket: {
                "bucket": comp.bucket,
                "b_fixed": comp.b_fixed,
                "b_broke": comp.b_broke,
                "n_discordant": comp.n_discordant,
                "p_value": _json_safe(comp.p_value),
            }
            for bucket, comp in report.comparisons.items()
        },
    }
