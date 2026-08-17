"""CAPSTONE — the public-dataset benchmark integration that ties every honest-benchmark piece together.

This module is the top of the benchmark pyramid: it takes a PUBLIC multi-hop-QA dataset (MuSiQue / 2Wiki /
HotpotQA), prepares it into stoa's open-retrieval corpus + queries.yaml (``datasets.prepare_dataset``),
durably ingests it into ONE committed brain (``batch_run.phase1_ingest``), scores FOUR arms per query
against it — ``closed_book`` (no retrieval), ``naive`` (plain-vector single shot), ``stoa`` (full engine),
and ``iterative`` (the IRCoT multi-round baseline) — and produces a statistically-rigorous, JSON-safe
report with clustered CIs, a paired variant-vs-baseline significance block (bootstrap CI + randomization
test + Holm–Bonferroni + McNemar), a cost distribution per arm, and the graph-added recall@5 delta.

Every measurement is computed by an ALREADY-SHIPPED, tested seam — this module only ORCHESTRATES:

* ``datasets.prepare_dataset``  — public dataset → corpus dir + queries.yaml (offline in tests).
* ``batch_run.phase1_ingest`` / ``load_checkpoint`` — durable paced resumable ingest into one brain.
* ``runner`` (``retrieve`` / ``synthesize_stream`` / ``_chat_scoped_llm`` / ``_primary_gold`` /
  ``_looks_like_decline``) + ``arms`` (``naive_settings`` / ``stoa_settings`` / ``closed_book_answer``)
  + ``iterative_arm.iterative_answer`` — the four arms' answers, traces, citations, and self-reported cost.
* ``metrics`` (``recall_at_k`` / ``all_recall_at_k`` / ``ndcg_at_k`` / ``mrr``) + ``answer_metrics``
  (``answer_scores`` = SQuAD EM/token-F1; ``support_f1`` = HotpotQA/MuSiQue Support-F1) — the scorers.
* ``bench_stats`` (``mean_ci`` / ``paired_diff_ci`` / ``randomization_test`` / ``holm_bonferroni`` /
  ``mcnemar_pass``) — the significance layer.

Additive-only: it edits NONE of the above. State lives under a ``--state-dir`` (``corpus/`` +
``queries.yaml`` + ``ingest_checkpoint.json`` + ``rows.jsonl``); phase 2 is resumable (a scored (query,
arm) pair is skipped on a re-run) and phase 3 is pure (loads the JSONL, no DB/LLM/network). ZERO engine
changes.

Truthfulness follows Meta's CRAG protocol (Comprehensive RAG benchmark, arXiv:2406.04744): +1 for a
correct answer, 0 for a truthful abstention, −1 for a wrong (hallucinated) answer — a score that PENALIZES
confabulation instead of rewarding it, so an over-answering system cannot game accuracy."""
from __future__ import annotations

import argparse
import json
import math
import os
import time
import uuid
from dataclasses import dataclass, fields
from pathlib import Path
from types import SimpleNamespace

from stoa.config import Settings
from stoa.db import make_session_factory, session_scope
from stoa.eval.bench import batch_run
from stoa.eval.bench.answer_metrics import answer_scores
from stoa.eval.bench.answer_metrics import support_f1 as support_f1_score
from stoa.eval.bench.arms import closed_book_answer, naive_settings, stoa_settings
from stoa.eval.bench.bench_stats import (
    holm_bonferroni,
    mcnemar_pass,
    mean_ci,
    paired_diff_ci,
    randomization_test,
)
from stoa.eval.bench.datasets import prepare_dataset
from stoa.eval.bench.iterative_arm import iterative_answer
from stoa.eval.bench.report import bucket_of
# Reuse the runner's cluster-id helper + the decline detector (import as module globals so a test could
# patch them, mirroring how batch_run imports _score_bench_query/_error_row from the runner).
from stoa.eval.bench.runner import _looks_like_decline, _primary_gold
from stoa.eval.fixtures import EvalQuery, EvalSet, load_eval_set
from stoa.eval.metrics import all_recall_at_k, mrr, ndcg_at_k, recall_at_k
from stoa.eval.usage import usage_capture
from stoa.ingest.retry import backoff_delay, is_recoverable
from stoa.providers.llm import get_llm
# retrieve/synthesize_stream/_chat_scoped_llm as module globals (patchable) — the same primitives the
# runner + iterative arm call; this module is a CLIENT of the engine, never an editor of it.
from stoa.retrieval.pipeline import _chat_scoped_llm, retrieve, synthesize_stream
from stoa.providers.models import Task
from stoa.tokens import count_tokens

# ── Constant short-answer READER (the retriever+reader benchmark protocol) ──────────────────────────
# For a DEFENSIBLE, literature-standard answer comparison (HippoRAG etc.), the reader is held CONSTANT
# across arms and only RETRIEVAL differs — so EM/token-F1 reflect retrieval quality, not answer verbosity.
# stoa's PRODUCT answer (`synthesize_stream`) is a full cited prose reply — correct-but-verbose, which
# tanks short-answer token-F1 (a validated pilot artifact: the verbose reply CONTAINED the gold — e.g.
# "…was Conrad II of Germany [4]." — yet scored F1≈0.10 vs 1.00 for the same fact answered tersely).
# So closed_book/naive/stoa answer the QA metric through THIS terse reader over their retrieved context;
# the iterative (IRCoT) arm keeps its own reasoning-derived short answer (its whole identity). A missing
# answer yields a truthful "I don't know" (a correct abstention, CRAG 0) rather than a hallucinated -1.
_READER_INSTR = (
    "Answer the question with the SHORTEST possible answer — just the entity, name, number, or date, "
    "no explanation and no full sentence. If the answer is not supported by the material, reply exactly: "
    "I don't know."
)


def _read_short_answer(reader_llm, question: str, context_texts: list[str], *, max_ctx: int = 8) -> str:
    """Elicit a terse answer from ``reader_llm`` over up to ``max_ctx`` context passages (empty for the
    closed-book arm → answer from prior knowledge, else abstain). The constant reader across arms."""
    if context_texts:
        ctx = "\n\n".join(context_texts[:max_ctx])
        prompt = f"{_READER_INSTR}\n\nContext:\n{ctx}\n\nQuestion: {question}\nShort answer:"
    else:
        prompt = (f"{_READER_INSTR} Answer from your own knowledge.\n\n"
                  f"Question: {question}\nShort answer:")
    return reader_llm.complete(prompt).strip()


def _record_reader_cost(row: "DatasetRow", meter, answer: str, llm, *, retrieval_calls: float) -> None:
    """Stamp llm_calls / retrieval_calls / output_tokens from a metered reader block. output_tokens uses
    the provider-metered total when present (real Bedrock meters ``complete()``), else a deterministic
    token count of the answer (FakeLLM meters 0) — nonzero under fakes without double-counting reality."""
    tot = meter.totals()
    row.llm_calls = float(tot.calls)
    row.retrieval_calls = retrieval_calls
    row.output_tokens = float(tot.output_tokens if tot.output_tokens > 0
                              else count_tokens(answer, llm.inference_model_id))


# The four arms, scored in this order per query (mirrors batch_run's arm loop, extended by iterative).
_ARMS: tuple[str, ...] = ("closed_book", "naive", "stoa", "iterative")
# The arms that actually retrieve — the ones a graph-added-recall delta is meaningful for.
_RETRIEVAL_ARMS: tuple[str, ...] = ("naive", "stoa", "iterative")


# ── DatasetRow — one scored (query, arm) result for the public-dataset benchmark ────────────────────
@dataclass
class DatasetRow:
    """One scored (query, arm) row for a public multi-hop-QA slice.

    Retrieval metrics (``*_recall*`` / ``ndcg_at_5`` / ``mrr_score`` / ``support_f1`` / ``retrieval_calls``)
    are NaN for ``closed_book`` (it never retrieves). ``truthfulness`` is the Meta-CRAG score
    (arXiv:2406.04744): +1 correct / 0 abstain / −1 wrong — stored as a float so it aggregates and
    round-trips like the other metrics (NaN = not applicable). Every float metric defaults to NaN; ``NaN``
    is the sentinel for "not applicable" throughout (aggregation + the paired tests skip it).

    * source-level ranked sets vs the gold SOURCE uuids: ``seed_*`` (seed stage), ``context_*`` / ``recall_*``
      / ``ndcg_at_5`` / ``mrr_score`` (the FINAL post-walk context ranking);
    * citation-level vs the gold LABELS: ``cited_*`` + ``support_f1`` (HotpotQA/MuSiQue Support-F1);
    * answer quality: ``answer_em`` / ``answer_f1`` (SQuAD EM/token-F1), ``truthfulness`` (CRAG), ``declined``;
    * cost: ``llm_calls`` / ``retrieval_calls`` / ``output_tokens`` / ``wall_ms``.
    """

    dataset: str
    query_id: str
    arm: str
    bucket: str
    primary_gold_source: str = ""
    error: str = ""
    # source-level recall (all-gold completeness + fractional recall@k) over seed / final-context ranks
    seed_all_recall: float = float("nan")
    context_all_recall: float = float("nan")
    cited_all_recall: float = float("nan")
    seed_recall_at_5: float = float("nan")
    recall_at_2: float = float("nan")
    recall_at_5: float = float("nan")
    cited_recall_at_5: float = float("nan")
    ndcg_at_5: float = float("nan")
    mrr_score: float = float("nan")
    # answer quality (SQuAD EM/F1 + CRAG truthfulness + Support-F1)
    answer_em: float = float("nan")
    answer_f1: float = float("nan")
    support_f1: float = float("nan")
    truthfulness: float = float("nan")   # CRAG: +1 correct / 0 abstain / −1 wrong (stored as float)
    declined: bool = False
    # cost
    llm_calls: float = float("nan")
    retrieval_calls: float = float("nan")
    output_tokens: float = float("nan")
    wall_ms: float = float("nan")


# The float-metric field names — exactly those whose dataclass default is a float (all NaN sentinels).
# These round-trip NaN <-> JSON null; strings/bools pass through. Computed from the dataclass so it can
# never drift from DatasetRow (identical technique to batch_run._FLOAT_FIELDS).
_FLOAT_FIELDS: frozenset[str] = frozenset(
    f.name for f in fields(DatasetRow) if isinstance(f.default, float)
)


# ── DatasetRow <-> JSON (NaN <-> null on the float metric fields) ───────────────────────────────────
def row_to_jsonobj(row: DatasetRow) -> dict:
    """Convert a ``DatasetRow`` to a JSON-safe dict: NaN float-metric fields become ``None`` (JSON null),
    everything else (bools/strings) passes through — so the emitted line is valid JSON."""
    obj: dict = {}
    for f in fields(DatasetRow):
        v = getattr(row, f.name)
        if f.name in _FLOAT_FIELDS and isinstance(v, float) and math.isnan(v):
            obj[f.name] = None
        else:
            obj[f.name] = v
    return obj


def row_from_jsonobj(d: dict) -> DatasetRow:
    """Reconstruct a ``DatasetRow`` from ``row_to_jsonobj``'s output: ``None`` becomes ``float('nan')``
    for the float-metric fields (the inverse of the null mapping), everything else passes through.
    Unknown keys are ignored so the format tolerates additive row-field growth."""
    names = {f.name for f in fields(DatasetRow)}
    kwargs: dict = {}
    for k, v in d.items():
        if k not in names:
            continue
        if k in _FLOAT_FIELDS:
            kwargs[k] = float("nan") if v is None else float(v)
        else:
            kwargs[k] = v
    return DatasetRow(**kwargs)


def append_row(jsonl_path: str, row: DatasetRow) -> None:
    """Append one ``DatasetRow`` as a JSON line (open 'a'). Written the instant a pair is scored, so a
    kill loses at most the single in-flight row (durable, resumable)."""
    with open(jsonl_path, "a") as fh:
        fh.write(json.dumps(row_to_jsonobj(row)) + "\n")


def load_rows(jsonl_path: str) -> list[DatasetRow]:
    """Load every ``DatasetRow`` from ``jsonl_path`` (missing file -> [] ; blank lines skipped)."""
    if not os.path.exists(jsonl_path):
        return []
    rows: list[DatasetRow] = []
    with open(jsonl_path) as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(row_from_jsonobj(json.loads(line)))
    return rows


def load_rows_by_arm(jsonl_path: str) -> dict[str, list[DatasetRow]]:
    """Group the JSONL rows by arm (missing file -> {})."""
    by_arm: dict[str, list[DatasetRow]] = {}
    for r in load_rows(jsonl_path):
        by_arm.setdefault(r.arm, []).append(r)
    return by_arm


def scored_pairs(jsonl_path: str) -> set[tuple[str, str]]:
    """The set of ``(query_id, arm)`` pairs already present in the JSONL (an error row counts — a pair
    with a recorded error is DONE, never retried forever)."""
    return {(r.query_id, r.arm) for r in load_rows(jsonl_path)}


# ── Per-(query, arm) scoring ────────────────────────────────────────────────────────────────────────
def _gold_uuids(q: EvalQuery, corpus) -> set[str]:
    """The gold SOURCE uuids for ``q`` on ``corpus`` — the gold labels that map to an ingested Source."""
    return {corpus.source_id_by_label[label]
            for label in q.relevant_source_ids
            if label in corpus.source_id_by_label}


def _fill_retrieval_metrics(row: DatasetRow, *, seed: list[str], ctx: list[str],
                            cited_titles: list[str], gold_uuids: set[str],
                            gold_labels: set[str], seed_k: int) -> None:
    """Compute the source-level + citation-level retrieval metrics for a retrieving arm.

    ``seed``/``ctx`` are Source-uuid strings (rank-ordered) scored vs ``gold_uuids``; ``cited_titles`` are
    citation titles (== the corpus filename == the gold label) scored vs ``gold_labels``. All-gold
    completeness (``all_recall_at_k``) uses each ranked set's own length (or a sensible floor) as k, so it
    asks "was EVERY gold reached anywhere in what we retrieved"; the fractional ``recall@k`` / ``ndcg@5`` /
    ``mrr`` are the standard IR cut-offs over the FINAL context ranking."""
    row.seed_all_recall = all_recall_at_k(seed, gold_uuids, seed_k)
    row.context_all_recall = all_recall_at_k(ctx, gold_uuids, len(ctx) or seed_k)
    row.cited_all_recall = all_recall_at_k(cited_titles, gold_labels, len(cited_titles) or 1)
    row.seed_recall_at_5 = recall_at_k(seed, gold_uuids, 5)
    row.recall_at_2 = recall_at_k(ctx, gold_uuids, 2)
    row.recall_at_5 = recall_at_k(ctx, gold_uuids, 5)
    row.cited_recall_at_5 = recall_at_k(cited_titles, gold_labels, 5)
    row.ndcg_at_5 = ndcg_at_k(ctx, gold_uuids, 5)
    row.mrr_score = mrr(ctx, gold_uuids)
    row.support_f1 = support_f1_score(cited_titles, list(gold_labels))["f1"]


def _fill_answer_metrics(row: DatasetRow, *, answer: str, q: EvalQuery) -> None:
    """Compute answer quality for ANY answering arm: SQuAD EM/token-F1 vs the gold answer + aliases, the
    decline flag, and the Meta-CRAG truthfulness score (arXiv:2406.04744).

    CRAG truthfulness = 0 for a truthful abstention (declined), else +1 when the answer is correct
    (exact-match, or token-F1 >= 0.6), else −1 (a wrong / hallucinated answer). Penalizing a wrong answer
    below an abstention is the whole point: an over-answering system can't inflate its score by guessing."""
    declined = _looks_like_decline(answer)
    sc = answer_scores(answer, q.answer, q.answer_aliases)
    row.answer_em = sc["em"]
    row.answer_f1 = sc["f1"]
    row.declined = declined
    row.truthfulness = 0.0 if declined else (
        1.0 if (row.answer_em == 1.0 or row.answer_f1 >= 0.6) else -1.0
    )


def score_dataset_query(*, session, settings: Settings, arm: str, arm_settings: Settings | None,
                        llm, q: EvalQuery, corpus, seed_k: int) -> DatasetRow:
    """Score ONE (query, arm) into a :class:`DatasetRow` against the ingested ``corpus``.

    ``corpus`` is duck-typed: ``corpus.brain_id`` (a UUID) and ``corpus.source_id_by_label`` (label ->
    Source-uuid str). ``arm_settings`` is the retrieval Settings for the naive/stoa arms (``None`` for
    closed_book/iterative); the base ``settings`` is used by the iterative arm (which internally neutralizes
    to plain vector per IRCoT round). ``dataset`` is stamped by :func:`phase2_score_dataset` afterwards.

    * ``closed_book`` — answer from prior knowledge only; retrieval metrics stay NaN; cost from its usage.
    * ``naive`` / ``stoa`` — run the real ``retrieve`` under this arm's Settings, synthesize the answer from
      THAT retrieval (like ``eval.run`` / ``runner``), and score seeds / final-context / citations vs gold.
    * ``iterative`` — the IRCoT multi-round baseline (``iterative_answer`` over the BASE settings); it
      reports its own answer, seed/context/citation sets, and multi-round cost.
    """
    row = DatasetRow(dataset="", query_id=q.id, arm=arm, bucket=bucket_of(q.id),
                     primary_gold_source=_primary_gold(q))
    gold_uuids = _gold_uuids(q, corpus)
    gold_labels = set(q.relevant_source_ids)

    reader_llm = llm.for_task(Task.CHAT)   # the CONSTANT short-answer reader (held fixed across arms)

    if arm == "closed_book":
        # No retrieval — the constant reader answers from prior knowledge only (or truthfully abstains).
        # Retrieval metrics + retrieval_calls stay NaN (nothing was retrieved).
        with usage_capture() as meter:
            answer = _read_short_answer(reader_llm, q.question, [])
        _record_reader_cost(row, meter, answer, llm, retrieval_calls=math.nan)
    elif arm == "iterative":
        res = iterative_answer(session=session, settings=settings, llm=llm,
                               brain_ids=[corpus.brain_id], question=q.question)
        answer = res.answer
        _fill_retrieval_metrics(row, seed=res.seed_source_ids, ctx=res.context_source_ids,
                                cited_titles=res.cited_sources, gold_uuids=gold_uuids,
                                gold_labels=gold_labels, seed_k=seed_k)
        row.llm_calls = float(res.llm_calls)
        row.retrieval_calls = float(res.retrieval_calls)
        row.output_tokens = float(res.output_tokens)
    else:
        # naive / stoa: retrieve under THIS arm's Settings, then answer via the CONSTANT reader over the
        # retrieved seed chunks — NOT stoa's verbose product `synthesize` (see _READER_INSTR: verbose
        # replies contain the fact but tank short-answer token-F1). Metering covers retrieve's LLM calls
        # + the reader completion. Retrieval metrics are computed from the trace exactly as before.
        with usage_capture() as meter:
            r = retrieve(session=session, settings=arm_settings, llm=llm,
                         brain_ids=[corpus.brain_id], question=q.question)
            trace = r.trace
            seed = list(trace.seed_source_ids) if trace else []
            ctx = list(trace.context_source_ids) if trace else []
            # Feed the reader THIS arm's FULL assembled context (r.context.text = seeds + graph-expanded —
            # exactly what synthesize_stream would consume), so stoa's graph contribution reaches the
            # reader instead of being stripped to pre-graph seeds. One block; the reader caps its own size.
            ctx_texts = [r.context.text] if getattr(r, "context", None) and r.context.text else []
            answer = _read_short_answer(reader_llm, q.question, ctx_texts, max_ctx=1)
        cited_titles = [c.source_title for c in r.citations]
        _fill_retrieval_metrics(row, seed=seed, ctx=ctx, cited_titles=cited_titles,
                                gold_uuids=gold_uuids, gold_labels=gold_labels, seed_k=seed_k)
        _record_reader_cost(row, meter, answer, llm, retrieval_calls=1.0)

    _fill_answer_metrics(row, answer=answer, q=q)
    return row


def _dataset_error_row(dataset: str, q: EvalQuery, arm: str, exc: Exception) -> DatasetRow:
    """An all-NaN row recording that this (query, arm) failed to score (mirrors runner._error_row for the
    DatasetRow shape) — so a provider 429 / DB hiccup marks the pair DONE instead of looping forever."""
    return DatasetRow(dataset=dataset, query_id=q.id, arm=arm, bucket=bucket_of(q.id),
                      primary_gold_source=_primary_gold(q), error=repr(exc))


# ── PHASE 2 — resumable per-(query, arm) scoring into JSONL ─────────────────────────────────────────
def phase2_score_dataset(*, factory, settings: Settings, llm, eval_set: EvalSet,
                         checkpoint: batch_run.IngestCheckpoint, jsonl_path: str, dataset: str,
                         arms: tuple[str, ...] = _ARMS, seed_k: int | None = None,
                         pace_s: float = 0.0, max_pairs: int | None = None,
                         _sleep=time.sleep) -> None:
    """PHASE 2 — resumable per-(query, arm) scoring into ``jsonl_path`` (reads only; no brain writes).

    Mirrors ``batch_run.phase2_score``: reconstructs a duck-typed ``corpus`` (``brain_id`` +
    ``source_id_by_label``) from ``checkpoint``, then scores each PENDING (query, arm) pair — in
    query x ``arms`` order, skipping pairs already in the JSONL — inside a FRESH ``session_scope`` with the
    shipped bounded retry/backoff. A pair that exhausts retries (or fails fatally) is written as an ERROR
    row (marked done). Each row is APPENDED the instant it is produced (durable), the ``dataset`` +
    ``wall_ms`` are stamped, ``max_pairs`` bounds this invocation, and ``_sleep(pace_s)`` paces between
    pairs (throttle-dodge; default 0.0). Resumable: a re-run skips every pair already in the JSONL.
    """
    corpus = SimpleNamespace(brain_id=uuid.UUID(checkpoint.brain_id),
                             source_id_by_label=checkpoint.source_id_by_label)
    k = seed_k if seed_k is not None else eval_set.seed_k
    arm_settings: dict[str, Settings | None] = {
        "closed_book": None,
        "naive": naive_settings(settings),
        "stoa": stoa_settings(settings),
        "iterative": None,
    }
    attempts_cap = settings.ingest_max_attempts
    done = scored_pairs(jsonl_path)

    scored = 0
    for q in eval_set.queries:
        for arm in arms:
            if (q.id, arm) in done:
                continue
            if max_pairs is not None and scored >= max_pairs:
                return                     # this invocation's slice is full — leave the rest for resume
            scored += 1
            t0 = time.monotonic()
            row: DatasetRow | None = None
            for attempt in range(1, attempts_cap + 1):
                try:
                    with session_scope(factory) as s:
                        row = score_dataset_query(session=s, settings=settings, arm=arm,
                                                  arm_settings=arm_settings.get(arm), llm=llm,
                                                  q=q, corpus=corpus, seed_k=k)
                    break                  # scored — the read-only txn commits (harmless) and we're done
                except Exception as exc:
                    if is_recoverable(exc) and attempt < attempts_cap:
                        _sleep(backoff_delay(attempt - 1, base=settings.ingest_retry_backoff_base,
                                             cap=settings.ingest_retry_backoff_cap))
                        print(f"  ~ dataset score: retry {attempt}/{attempts_cap} "
                              f"for {q.id}/{arm}: {exc}")
                        continue
                    row = _dataset_error_row(dataset, q, arm, exc)
                    break
            row.dataset = dataset          # stamp (the score path leaves dataset="")
            row.wall_ms = (time.monotonic() - t0) * 1000.0
            append_row(jsonl_path, row)
            print(f"  · dataset score {arm:11s} {q.id}: {row.wall_ms:6.0f}ms"
                  + (f"  ERROR {row.error}" if row.error else ""))
            _sleep(pace_s)                 # pace between pairs (throttle-dodge; default 0.0)


# ── PHASE 3 — pure aggregation + significance + render ──────────────────────────────────────────────
# Every per-query metric aggregated per arm (mean + clustered CI).
_METRICS: tuple[str, ...] = (
    "seed_all_recall", "context_all_recall", "cited_all_recall",
    "seed_recall_at_5", "recall_at_2", "recall_at_5", "cited_recall_at_5",
    "ndcg_at_5", "mrr_score",
    "answer_em", "answer_f1", "support_f1", "truthfulness",
)
# The headline family the paired variant-vs-baseline test + Holm correction runs over.
_HEADLINE: tuple[str, ...] = ("recall_at_5", "answer_f1", "answer_em", "truthfulness",
                              "cited_recall_at_5")
# Cost fields summarized as a mean/median/p90 distribution per arm.
_COST: tuple[str, ...] = ("llm_calls", "retrieval_calls", "output_tokens", "wall_ms")
# Human labels (only truthfulness gets a special CRAG tag).
_METRIC_LABELS: dict[str, str] = {"truthfulness": "truthfulness (CRAG)"}


def _is_nan(v) -> bool:
    return isinstance(v, float) and math.isnan(v)


def _clean(values: list[float]) -> list[float]:
    """Drop NaN entries (undefined per-query scores don't participate)."""
    return [float(v) for v in values if not _is_nan(v)]


def _mean(values: list[float]) -> float:
    clean = _clean(values)
    return sum(clean) / len(clean) if clean else math.nan


def _median(values: list[float]) -> float:
    clean = sorted(_clean(values))
    if not clean:
        return math.nan
    n = len(clean)
    mid = n // 2
    return clean[mid] if n % 2 else (clean[mid - 1] + clean[mid]) / 2.0


def _p90(values: list[float]) -> float:
    """The 90th percentile (linear interpolation between order statistics). NaN when empty."""
    clean = sorted(_clean(values))
    if not clean:
        return math.nan
    if len(clean) == 1:
        return clean[0]
    rank = 0.90 * (len(clean) - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return clean[lo]
    return clean[lo] + (clean[hi] - clean[lo]) * (rank - lo)


def _clusters(rows: list[DatasetRow]) -> list[str]:
    """Bootstrap cluster id per row: ``primary_gold_source`` (fall back to ``query_id`` when absent), so
    correlated same-source rows can't yield a falsely-tight interval."""
    return [r.primary_gold_source or r.query_id for r in rows]


def _json_safe(obj):
    """Recursively map NaN floats -> None so ``json.dumps(..., allow_nan=False)`` succeeds (NaN is the
    'not applicable' sentinel; null is its unambiguous JSON spelling)."""
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, float) and math.isnan(obj):
        return None
    return obj


def phase3_report(jsonl_path: str, *, dataset: str, baseline: str = "naive", variant: str = "stoa",
                  cluster_seed: int = 12345) -> dict:
    """PHASE 3 — pure: aggregate the JSONL rows into a JSON-safe report. No DB/LLM/network.

    Per arm: a clustered-bootstrap mean+CI for every metric (clustered by ``primary_gold_source``), a
    cost distribution (mean/median/p90 of the cost fields), and — for each RETRIEVAL arm — the
    graph-added recall@5 (mean recall@5 minus mean seed-recall@5, i.e. what the graph walk adds over the
    raw seed stage). Headline: the paired ``variant``-vs-``baseline`` comparison for each metric in
    ``{recall@5, answer_f1, answer_em, truthfulness, cited_recall@5}`` — a clustered paired-diff CI + a
    two-sided randomization test (rows aligned by query_id, so same bucket) + Holm–Bonferroni across the
    p-value family — plus a McNemar test on the EM-correct binary. All NaN -> null in the returned dict.
    """
    by_arm = load_rows_by_arm(jsonl_path)
    arms_present = [a for a in _ARMS if a in by_arm] + [a for a in by_arm if a not in _ARMS]

    # ---- per-arm aggregation -----------------------------------------------------------------------
    arms_out: dict[str, dict] = {}
    for arm in arms_present:
        rows = by_arm[arm]
        clusters = _clusters(rows)
        metrics_out: dict[str, dict] = {}
        for metric in _METRICS:
            metrics_out[metric] = mean_ci([getattr(r, metric) for r in rows], clusters,
                                          seed=cluster_seed)
        cost_out: dict[str, dict] = {}
        for field in _COST:
            vals = [getattr(r, field) for r in rows]
            cost_out[field] = {"mean": _mean(vals), "median": _median(vals), "p90": _p90(vals)}
        arm_entry: dict = {"n": len(rows), "metrics": metrics_out, "cost": cost_out}
        if arm in _RETRIEVAL_ARMS:
            rec5 = metrics_out["recall_at_5"]["mean"]
            seed5 = metrics_out["seed_recall_at_5"]["mean"]
            arm_entry["graph_added_recall_at_5"] = (
                math.nan if (_is_nan(rec5) or _is_nan(seed5)) else rec5 - seed5
            )
        arms_out[arm] = arm_entry

    # ---- headline paired variant-vs-baseline -------------------------------------------------------
    paired_out: dict[str, dict] = {}
    mcnemar_out: dict = {"b_fixed": 0, "b_broke": 0, "n_discordant": 0, "p_value": math.nan}
    base_rows = {r.query_id: r for r in by_arm.get(baseline, [])}
    var_rows = {r.query_id: r for r in by_arm.get(variant, [])}
    common = sorted(set(base_rows) & set(var_rows))
    if common:
        cluster_ids = [base_rows[q].primary_gold_source or q for q in common]
        pvals: dict[str, float] = {}
        for metric in _HEADLINE:
            a_vals = [getattr(base_rows[q], metric) for q in common]   # baseline
            b_vals = [getattr(var_rows[q], metric) for q in common]    # variant
            diff = paired_diff_ci(a_vals, b_vals, cluster_ids, seed=cluster_seed)
            rand = randomization_test(a_vals, b_vals, cluster_ids, seed=cluster_seed)
            paired_out[metric] = {
                "mean_diff": diff["mean_diff"], "lo": diff["lo"], "hi": diff["hi"], "n": diff["n"],
                "observed_diff": rand["observed_diff"], "p_value": rand["p_value"],
            }
            pvals[metric] = rand["p_value"]
        # Holm-Bonferroni across the paired-p family (skip NaN p-values — an undefined metric isn't a
        # hypothesis under test), then attach the adjusted p + reject flag back onto each metric.
        holm_input = {m: p for m, p in pvals.items() if not _is_nan(p)}
        holm = holm_bonferroni(holm_input)
        for metric in _HEADLINE:
            h = holm.get(metric)
            paired_out[metric]["holm_p"] = h["p_adjusted"] if h else math.nan
            paired_out[metric]["holm_reject"] = bool(h["reject"]) if h else False
        # McNemar on the EM-correct binary (an answer is "correct" iff exact-match == 1.0).
        a_pass = [base_rows[q].answer_em == 1.0 for q in common]
        b_pass = [var_rows[q].answer_em == 1.0 for q in common]
        mcnemar_out = mcnemar_pass(a_pass, b_pass)

    result = {
        "dataset": dataset,
        "baseline": baseline,
        "variant": variant,
        "n_rows": sum(len(rows) for rows in by_arm.values()),
        "arms": arms_out,
        "paired": paired_out,
        "mcnemar": mcnemar_out,
    }
    return _json_safe(result)


def _fmt(v) -> str:
    """Two-decimal float, or 'n/a' for a NaN/None value."""
    if v is None or _is_nan(v):
        return "n/a"
    return f"{float(v):.2f}"


def _fmt_ci(entry: dict) -> str:
    """A metric's ``mean [lo, hi]`` cell (n/a when undefined)."""
    mean, lo, hi = entry.get("mean"), entry.get("lo"), entry.get("hi")
    if mean is None or lo is None or hi is None:
        return "n/a"
    return f"{_fmt(mean)} [{_fmt(lo)}, {_fmt(hi)}]"


def render_dataset_report(result: dict) -> str:
    """Render the phase-3 ``result`` as Markdown: a per-arm metric table (mean [lo, hi]), the paired
    ``variant``-vs-``baseline`` significance block (Δ, CI, randomization p, Holm-adjusted p, McNemar), a
    per-arm cost table, and a one-line graph-added recall@5."""
    arms = list(result["arms"].keys())
    lines: list[str] = []
    lines.append(f"# Public-dataset benchmark — {result['dataset']}")
    lines.append("")
    lines.append(f"arms: {', '.join(arms)}  ·  rows: {result['n_rows']}")
    lines.append("")

    # ---- per-arm metrics ---------------------------------------------------------------------------
    lines.append("## Per-arm metrics (mean [95% CI])")
    lines.append("")
    lines.append("| metric | " + " | ".join(arms) + " |")
    lines.append("|" + "---|" * (len(arms) + 1))
    for metric in _METRICS:
        label = _METRIC_LABELS.get(metric, metric)
        cells = [_fmt_ci(result["arms"][arm]["metrics"][metric]) for arm in arms]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    lines.append("")
    # one-line graph-added recall@5 across the retrieval arms
    ga = ", ".join(f"{arm}={_fmt(result['arms'][arm].get('graph_added_recall_at_5'))}"
                   for arm in arms if arm in _RETRIEVAL_ARMS)
    lines.append(f"graph-added recall@5 (recall@5 − seed-recall@5): {ga}")
    lines.append("")

    # ---- paired significance -----------------------------------------------------------------------
    lines.append(f"## Paired significance ({result['variant']} vs {result['baseline']})")
    lines.append("")
    lines.append("| metric | Δ (mean_diff) | 95% CI | randomization p | Holm-adj p | reject |")
    lines.append("|---|---|---|---|---|---|")
    for metric in _HEADLINE:
        p = result["paired"].get(metric)
        label = _METRIC_LABELS.get(metric, metric)
        if not p:
            lines.append(f"| {label} | n/a | n/a | n/a | n/a | n/a |")
            continue
        ci = f"[{_fmt(p.get('lo'))}, {_fmt(p.get('hi'))}]"
        lines.append(
            f"| {label} | {_fmt(p.get('mean_diff'))} | {ci} | {_fmt(p.get('p_value'))} | "
            f"{_fmt(p.get('holm_p'))} | {'yes' if p.get('holm_reject') else 'no'} |")
    lines.append("")
    mc = result["mcnemar"]
    lines.append(
        f"McNemar (EM-correct, {result['variant']} vs {result['baseline']}): "
        f"b_fixed={mc['b_fixed']}, b_broke={mc['b_broke']}, "
        f"n_discordant={mc['n_discordant']}, p={_fmt(mc['p_value'])}")
    lines.append("")

    # ---- cost --------------------------------------------------------------------------------------
    lines.append("## Cost (per query: mean / median / p90)")
    lines.append("")
    lines.append("| arm | " + " | ".join(_COST) + " |")
    lines.append("|" + "---|" * (len(_COST) + 1))
    for arm in arms:
        cells = []
        for field in _COST:
            c = result["arms"][arm]["cost"][field]
            cells.append(f"{_fmt(c['mean'])} / {_fmt(c['median'])} / {_fmt(c['p90'])}")
        lines.append(f"| {arm} | " + " | ".join(cells) + " |")
    lines.append("")
    return "\n".join(lines)


# ── CLI entry point ─────────────────────────────────────────────────────────────────────────────────
def main(argv: list[str] | None = None) -> int:
    """Drive the requested phase(s) for a public-dataset benchmark run. Builds ``Settings()`` from the
    environment, a session factory, and the configured LLM; all state lives under ``--state-dir``
    (``corpus/`` + ``queries.yaml`` + ``ingest_checkpoint.json`` + ``rows.jsonl``)."""
    ap = argparse.ArgumentParser(
        prog="stoa-bench-dataset",
        description="Capstone public-dataset benchmark: prep → ingest → score 4 arms → report.")
    ap.add_argument("--dataset", choices=["musique", "2wiki", "hotpotqa"], required=True)
    ap.add_argument("--n", type=int, default=100, help="number of questions to sample")
    ap.add_argument("--seed", type=int, default=7, help="sampling seed (deterministic)")
    ap.add_argument("--state-dir", required=True,
                    help="dir holding corpus/ + queries.yaml + ingest_checkpoint.json + rows.jsonl")
    ap.add_argument("--cache-dir", default="eval/bench_cache", help="raw-dataset download cache dir")
    ap.add_argument("--pace", type=float, default=0.0, help="seconds to sleep between units")
    ap.add_argument("--max-docs", type=int, default=None, help="bound phase-1 docs this invocation")
    ap.add_argument("--max-pairs", type=int, default=None, help="bound phase-2 pairs this invocation")
    ap.add_argument("--arms", default=",".join(_ARMS), help="comma list of arms (default: all four)")
    ap.add_argument("--phase", choices=["prep", "1", "2", "3", "all"], default="all",
                    help="which phase(s) to run (default: all)")
    ap.add_argument("--save", default=None, help="write the phase-3 JSON report to this path")
    args = ap.parse_args(argv)

    settings = Settings()
    factory = make_session_factory(settings)
    llm = get_llm(settings)

    state = Path(args.state_dir)
    state.mkdir(parents=True, exist_ok=True)
    corpus_dir = str(state / "corpus")
    queries_path = str(state / "queries.yaml")
    checkpoint_path = str(state / "ingest_checkpoint.json")
    jsonl_path = str(state / "rows.jsonl")
    arms = tuple(a.strip() for a in args.arms.split(",") if a.strip())

    if args.phase in ("prep", "all"):
        prepare_dataset(args.dataset, n=args.n, seed=args.seed, cache_dir=args.cache_dir,
                        out_corpus_dir=corpus_dir, out_queries_path=queries_path)

    if args.phase in ("1", "all"):
        batch_run.phase1_ingest(factory=factory, settings=settings, llm=llm, corpus_dir=corpus_dir,
                                checkpoint_path=checkpoint_path, pace_s=args.pace,
                                max_docs=args.max_docs)

    if args.phase in ("2", "all"):
        ckpt = batch_run.load_checkpoint(checkpoint_path)
        if not ckpt.brain_id:
            print("  ! phase 2: no ingested brain in the checkpoint — run phase 1 first.")
            return 1
        eval_set = load_eval_set(queries_path)
        phase2_score_dataset(factory=factory, settings=settings, llm=llm, eval_set=eval_set,
                             checkpoint=ckpt, jsonl_path=jsonl_path, dataset=args.dataset,
                             arms=arms, pace_s=args.pace, max_pairs=args.max_pairs)

    if args.phase in ("3", "all"):
        result = phase3_report(jsonl_path, dataset=args.dataset)
        print(render_dataset_report(result))
        if args.save:
            with open(args.save, "w") as fh:
                json.dump(result, fh, indent=2)
            print(f"  · wrote {args.save}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
