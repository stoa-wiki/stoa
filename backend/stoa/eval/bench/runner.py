"""Bench RUNNER: the honesty gate + per-(query, arm) orchestration for the honest benchmark.

This module drives the whole benchmark end-to-end and returns a :class:`BenchRunResult` carrying the
per-bucket :class:`~stoa.eval.bench.report.BenchReport`, the :class:`GateResult`, and the raw rows:

* ``honesty_gate`` (D1) — a PURE, fast pre-filter that removes questions the NAIVE floor already
  "solves" from the HARD buckets (multi_hop / alias / temporal / hard_negative). A benchmark whose
  headline questions the dumb baseline already aces is self-congratulatory: the interesting signal is
  only on the questions the naive arm CAN'T do, so keeping too-easy items would silently inflate the
  full-engine's apparent win. The always-answerable-or-abstain buckets (unanswerable / control /
  other) are NEVER gated — they exist to catch over-answering / regressions, not to be "won".
* ``run_bench`` (D2) — ingest the corpus ONCE, then for each query score the three arms
  (closed_book / naive / stoa) each inside its own SAVEPOINT (mirroring ``eval.run`` so one query's
  failure can't abort the run), apply the honesty gate over the naive rows, keep only the surviving
  query ids across ALL arms, and build the report on the kept rows.

Additive-only: it IMPORTS and CALLS the shipped engine + eval seams (``retrieve``/``synthesize_stream``/
``ingest_corpus``/the pure scorers) and modifies none of them. Unlike ``arms.py`` this module is NOT
engine-independent — a runner must call the engine it measures."""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from stoa.config import Settings
from stoa.eval.bench.arms import closed_book_answer, naive_settings, stoa_settings
from stoa.eval.bench.report import BenchReport, BenchRow, bucket_of, build_report
from stoa.eval.bench.scoring import (
    answer_point_f1,
    answer_points_hit,
    citation_scores,
    crag_score,
)
from stoa.eval.corpus import ingest_corpus
from stoa.eval.fixtures import EvalQuery, EvalSet
from stoa.eval.judge import Judge
from stoa.eval.metrics import all_recall_at_k, mrr, ndcg_at_k, passage_recall_at_k
from stoa.eval.run import _looks_like_decline
from stoa.eval.usage import usage_capture
from stoa.providers.llm import LLMProvider
from stoa.retrieval.pipeline import _chat_scoped_llm, retrieve, synthesize_stream
from stoa.tokens import count_tokens

# The HARD buckets that get honesty-gated: a query here is dropped if the NAIVE baseline already
# solves it (see honesty_gate). The abstain/regression buckets (unanswerable / control / other) are
# NEVER gated — they measure over-answering and no-regression, not a "win", so an easy one is signal.
_GATED_BUCKETS: frozenset[str] = frozenset({"multi_hop", "alias", "temporal", "hard_negative"})

# arm order the runner scores (and the report groups by). closed_book + naive are the two floors the
# full engine (stoa) must beat.
_ARMS: tuple[str, ...] = ("closed_book", "naive", "stoa")


def _is_nan(v: object) -> bool:
    """True iff ``v`` is a float NaN (ints/bools/strings/None → False, never raises)."""
    return isinstance(v, float) and math.isnan(v)


@dataclass
class GateResult:
    """The honesty gate's decision over the naive arm.

    * ``kept_ids`` — query ids that survive into the report (all non-gated buckets, plus gated-bucket
      queries the naive arm did NOT already solve). Order-preserving over the input rows.
    * ``excluded_ids`` — gated-bucket queries the naive floor already solved (too easy → dropped).
    * ``pass_rate_by_bucket`` — for each GATED bucket that appeared, the fraction of its queries kept
      (1.0 = nothing was too easy; a low value flags a bucket the naive baseline already largely
      solves, i.e. it isn't discriminating). Non-gated buckets never appear here.
    """

    kept_ids: list[str] = field(default_factory=list)
    excluded_ids: list[str] = field(default_factory=list)
    pass_rate_by_bucket: dict[str, float] = field(default_factory=dict)


def _naive_solves(row: BenchRow, f1_threshold: float) -> bool:
    """Whether the NAIVE arm already "solves" this query (→ too easy for a hard bucket).

    Solved := every gold source retrieved (``all_recall >= 1.0``) AND the answer is right — either
    ``answer_hit`` (all required points covered) OR ``answer_point_f1 >= f1_threshold``. NaN metrics
    (no retrieval / undefined) can never satisfy the ``>=`` comparisons, so an errored or
    unmeasured naive row is (correctly) NOT counted as solved and is kept.
    """
    all_gold_retrieved = (not _is_nan(row.all_recall)) and row.all_recall >= 1.0
    if not all_gold_retrieved:
        return False
    return bool(row.answer_hit) or (
        (not _is_nan(row.answer_point_f1)) and row.answer_point_f1 >= f1_threshold
    )


def honesty_gate(naive_rows: list[BenchRow], *, f1_threshold: float = 0.6) -> GateResult:
    """Filter out too-easy HARD-bucket queries the NAIVE baseline already solves.

    For a query whose bucket is in ``{multi_hop, alias, temporal, hard_negative}``, it is EXCLUDED
    when the naive arm already solves it (``_naive_solves``) and KEPT otherwise. Every query in an
    un-gated bucket (``unanswerable``/``control``/``other``) is ALWAYS kept. Pure + fast — depends
    only on the recorded naive-arm metrics, no DB/LLM/network.
    """
    result = GateResult()
    total: dict[str, int] = {}       # gated-bucket → #queries seen
    kept_count: dict[str, int] = {}  # gated-bucket → #queries kept
    for row in naive_rows:
        if row.bucket in _GATED_BUCKETS:
            total[row.bucket] = total.get(row.bucket, 0) + 1
            if _naive_solves(row, f1_threshold):
                result.excluded_ids.append(row.query_id)
            else:
                result.kept_ids.append(row.query_id)
                kept_count[row.bucket] = kept_count.get(row.bucket, 0) + 1
        else:
            result.kept_ids.append(row.query_id)
    result.pass_rate_by_bucket = {
        bucket: kept_count.get(bucket, 0) / n for bucket, n in total.items()
    }
    return result


@dataclass
class BenchRunResult:
    """The full benchmark result: the per-bucket ``report``, the honesty ``gate`` decision, and the
    RAW per-arm rows (``rows_by_arm``, pre-gate) so a caller can inspect individual (query, arm)
    outcomes — including error rows — that the aggregated report skips."""

    report: BenchReport
    gate: GateResult
    rows_by_arm: dict[str, list[BenchRow]] = field(default_factory=dict)


def _primary_gold(q: EvalQuery) -> str:
    """The cluster id for a query's rows: its first gold source (falls back to the query id when the
    query has no gold — e.g. an unanswerable question)."""
    return q.relevant_source_ids[0] if q.relevant_source_ids else q.id


def _error_row(q: EvalQuery, arm: str, exc: Exception) -> BenchRow:
    """An all-NaN row recording that this (query, arm) failed to score — mirrors ``eval.run``'s
    per-query error isolation so a provider 429 / DB hiccup on one arm doesn't sink the whole run."""
    return BenchRow(
        query_id=q.id,
        bucket=bucket_of(q.id),
        arm=arm,
        no_answer_expected=q.no_answer_expected,
        primary_gold_source=_primary_gold(q),
        error=repr(exc),
    )


def _score_bench_query(*, session: Session, arm: str, arm_settings: Settings | None,
                       llm: LLMProvider, q: EvalQuery, corpus, seed_k: int,
                       f1_threshold: float) -> BenchRow:
    """Score ONE (query, arm) into a :class:`BenchRow`.

    * ``closed_book`` — answer from prior knowledge only (``closed_book_answer``), no retrieval, so
      the retrieval metrics stay NaN and there are no cited sources.
    * ``naive`` / ``stoa`` — run the real engine ``retrieve`` under this arm's Settings, synthesize
      the answer from THAT retrieval (so the scored answer == the answer's own context, exactly like
      ``eval.run``), and compute retrieval metrics from the trace + citations from ``r.citations``.

    Answer-quality metrics (``answer_point_f1``/``answer_hit``/``crag``) + citation scores are then
    computed for BOTH arm families from the produced answer. Judge-free by design (see ``scoring``)."""
    row = BenchRow(
        query_id=q.id,
        bucket=bucket_of(q.id),
        arm=arm,
        no_answer_expected=q.no_answer_expected,
        primary_gold_source=_primary_gold(q),
    )

    if arm == "closed_book":
        # No retrieval; closed_book_answer meters its own usage (and deterministically counts output
        # when the provider didn't) — use those totals directly (a second capture would miss them,
        # since record_usage routes to the INNERMOST active meter).
        answer, usage = closed_book_answer(llm=llm, question=q.question)
        cited_sources: list[str] = []
        row.llm_calls = float(usage.calls)
        row.output_tokens = float(usage.output_tokens)
    else:
        # Meter retrieve + synthesis for THIS arm; mirror eval.run's cost accounting (stream() is not
        # metered under FakeLLM/eval, so count the produced answer's output tokens deterministically).
        with usage_capture() as meter:
            r = retrieve(session=session, settings=arm_settings, llm=llm,
                         brain_ids=[corpus.brain_id], question=q.question)
            trace = r.trace
            seed_sources = trace.seed_source_ids if trace else []
            gold_ids = {corpus.source_id_by_label[label]
                        for label in q.relevant_source_ids
                        if label in corpus.source_id_by_label}
            if not q.no_answer_expected:
                # retrieval metrics vs the query's gold (source-level + passage-level), mirroring
                # eval.run's _score_query. Left NaN for unanswerable questions (nothing gold to find).
                row.all_recall = all_recall_at_k(seed_sources, gold_ids, seed_k)
                row.ndcg = ndcg_at_k(seed_sources, gold_ids, seed_k)
                row.mrr = mrr(seed_sources, gold_ids)
                seed_chunk_texts = [sc.text for sc in (trace.seed_chunk_texts if trace else [])]
                row.passage_recall = passage_recall_at_k(
                    seed_chunk_texts, [g.quote for g in q.gold_passages], seed_k)
            chat_llm = _chat_scoped_llm(session, llm, [corpus.brain_id])
            answer = "".join(synthesize_stream(chat_llm, r)).strip()
        # citations are derived from the retrieved context (Citation.source_title == the corpus
        # filename == the query's gold label), so citation scoring matches directly against gold.
        cited_sources = [c.source_title for c in r.citations]
        tot = meter.totals()
        row.llm_calls = float(tot.calls)
        row.output_tokens = float(tot.output_tokens + count_tokens(answer, llm.inference_model_id))

    # Answer-quality + citation scoring (both arm families; judge-free).
    row.declined = _looks_like_decline(answer)
    row.answer_point_f1 = answer_point_f1(answer, q.expected_answer_points)
    # answer_hit: every required point covered (answerable), or a correct decline (unanswerable).
    row.answer_hit = row.declined if q.no_answer_expected \
        else answer_points_hit(answer, q.expected_answer_points, f1_threshold)
    row.crag = crag_score(answer=answer, points=q.expected_answer_points,
                          no_answer_expected=q.no_answer_expected, declined=row.declined)
    cite = citation_scores(cited_sources, q.relevant_source_ids)
    row.citation_precision = cite["precision"]
    row.citation_coverage = cite["coverage"]
    return row


def run_bench(*, session: Session, settings: Settings, llm: LLMProvider,
              judge: Judge | None = None, eval_set: EvalSet, corpus_dir: str,
              judge_model: str = "", seed_k: int | None = None,
              f1_threshold: float = 0.6) -> BenchRunResult:
    """Run the honest benchmark end-to-end and return a :class:`BenchRunResult`.

    Flow: ingest the corpus ONCE (all arms differ only in retrieval-time Settings, so a single ingest
    is valid), then for each query score the three arms (closed_book / naive / stoa) — each inside its
    own SAVEPOINT so one (query, arm) failure records an error row and the run continues (mirrors
    ``eval.run.score_arm``). Finally apply :func:`honesty_gate` over the naive rows, keep only the
    surviving query ids across ALL arms, and build the report on the kept rows.

    ``seed_k`` defaults to ``eval_set.seed_k``. ``judge``/``judge_model`` are accepted for signature
    compatibility (and future judge-scored metrics); the core bench metrics are deliberately
    LLM-judge-free (see ``scoring``), so the runner produces a full report with no judge supplied."""
    corpus = ingest_corpus(session=session, settings=settings, llm=llm,
                           corpus_dir=corpus_dir, brain_name="bench-corpus")
    session.flush()
    k = seed_k if seed_k is not None else eval_set.seed_k
    arm_settings: dict[str, Settings | None] = {
        "closed_book": None,
        "naive": naive_settings(settings),
        "stoa": stoa_settings(settings),
    }

    rows_by_arm: dict[str, list[BenchRow]] = {arm: [] for arm in _ARMS}
    for q in eval_set.queries:
        for arm in _ARMS:
            # Per-(query, arm) SAVEPOINT: a single failure (provider 429/timeout, DB hiccup) must not
            # void the run nor leave the Session in a failed-txn state — roll back just this arm's
            # reads, record an error row, and keep going. The ingested corpus survives.
            sp = session.begin_nested()
            t0 = time.monotonic()
            try:
                row = _score_bench_query(session=session, arm=arm,
                                         arm_settings=arm_settings[arm], llm=llm,
                                         q=q, corpus=corpus, seed_k=k, f1_threshold=f1_threshold)
                sp.commit()
            except Exception as exc:  # one (query, arm) failure must not sink the run
                sp.rollback()
                row = _error_row(q, arm, exc)
            row.wall_ms = (time.monotonic() - t0) * 1000.0
            print(f"  · bench {arm:11s} {q.id}: {row.wall_ms:6.0f}ms"
                  + (f"  ERROR {row.error}" if row.error else ""))
            rows_by_arm[arm].append(row)

    gate = honesty_gate(rows_by_arm["naive"], f1_threshold=f1_threshold)
    kept = set(gate.kept_ids)
    kept_rows = {arm: [r for r in rows if r.query_id in kept]
                 for arm, rows in rows_by_arm.items()}
    report = build_report(kept_rows)
    return BenchRunResult(report=report, gate=gate, rows_by_arm=rows_by_arm)
