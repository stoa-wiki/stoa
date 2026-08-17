"""LongMemEval long-term-memory benchmark → stoa's retrieval engine (additive; ZERO engine edits).

LongMemEval (Wu et al., ICLR'25, arXiv:2410.10813) measures whether a memory-augmented assistant can
answer a question about a specific past fact buried in a LONG chat history ("haystack") of ~48 prior
sessions (median), across six ability types — single-session-user / single-session-assistant /
single-session-preference / multi-session / temporal-reasoning / knowledge-update — plus ABSTENTION
items (``question_id`` ends ``_abs``) where the fact is NOT in the haystack and the system must DECLINE.

The core shape differs from the pooled public-dataset capstone (``dataset_run``): here every question
owns its OWN ~48-session haystack, so the benchmark is ONE BRAIN PER QUESTION — the runner loops over
questions, ingests that question's sessions into its own brain, scores the arms against it, and moves on.
Everything else is REUSED, never re-implemented:

* ``batch_run.phase1_ingest`` / ``load_checkpoint`` — durable, paced, resumable per-doc-committed ingest
  into ONE brain; called once PER QUESTION (each question gets its own ``corpus_dir`` + ``checkpoint``).
* ``dataset_run.score_dataset_query`` — the per-(query, arm) scorer that runs the four arms
  (closed_book / naive / stoa / iterative) through the CONSTANT short-answer reader + the CRAG
  truthfulness score, and ``dataset_run``'s ``DatasetRow`` + JSONL seam (``append_row`` / ``load_rows`` /
  ``scored_pairs`` / ``row_*_jsonobj``) + the ``_ARMS`` order + the pure aggregation helpers.
* ``bench_stats`` (``mean_ci`` / ``paired_diff_ci`` / ``randomization_test`` / ``holm_bonferroni`` /
  ``mcnemar_pass``) — the significance layer.
* ``arms.naive_settings`` / ``arms.stoa_settings`` — the baseline/full-engine Settings.

Two conversation-shape adaptations (the only genuinely NEW logic here):

* stoa has no native per-document DATE field, so each session is rendered to a Markdown doc with its
  timestamp INLINED in a header (``# Conversation on <date>``) — the only way the temporal-reasoning and
  knowledge-update questions can reach the date at retrieval/read time.
* the CATEGORY (question_type) is carried on the reused ``DatasetRow.dataset`` field so phase-3 can group
  the report by ability type; abstention accuracy (correct == declined, i.e. CRAG truthfulness == 0) is
  reported SEPARATELY over the ``_abs`` questions.

State lives under ``--out-root``: ``{out_root}/{question_id}/corpus/*.md`` +
``{out_root}/{question_id}/ingest_checkpoint.json`` per question, one shared ``{out_root}/rows.jsonl``,
and ``{out_root}/manifest.json``. The run is resumable (a fully-scored question is skipped; a scored
(question, arm) pair is skipped) and the report is pure. ZERO engine changes."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import SimpleNamespace

from stoa.config import Settings
from stoa.db import make_session_factory, session_scope
from stoa.eval.bench import batch_run
from stoa.eval.bench.arms import naive_settings, stoa_settings
from stoa.eval.bench.bench_stats import (
    holm_bonferroni,
    mcnemar_pass,
    mean_ci,
    paired_diff_ci,
    randomization_test,
)
# Reuse dataset_run's DatasetRow + JSONL seam + per-(query, arm) scorer + pure aggregation helpers.
from stoa.eval.bench.dataset_run import (
    _COST,
    _dataset_error_row,
    _is_nan,
    _json_safe,
    _mean,
    _median,
    _p90,
    DatasetRow,
    append_row,
    load_rows,
    load_rows_by_arm,
    score_dataset_query,
    scored_pairs,
)
from stoa.eval.fixtures import EvalQuery
from stoa.ingest.retry import backoff_delay, is_recoverable
from stoa.providers.llm import get_llm

# The four arms, scored in this order per question (mirrors dataset_run._ARMS).
_ARMS: tuple[str, ...] = ("closed_book", "naive", "stoa", "iterative")
# The LongMemEval metric family aggregated per (type, arm) — the memory-answer + retrieval quality set.
_LME_METRICS: tuple[str, ...] = ("answer_em", "answer_f1", "truthfulness",
                                 "recall_at_5", "cited_recall_at_5")
# The headline family the paired stoa-vs-naive test + Holm correction runs over.
_LME_HEADLINE: tuple[str, ...] = ("answer_em", "answer_f1", "truthfulness")
# Human labels (only truthfulness gets the CRAG tag).
_METRIC_LABELS: dict[str, str] = {"truthfulness": "truthfulness (CRAG)"}
# The question types that get the date-context prefix (the ones whose answer hinges on the "now").
_DATE_PREFIXED_TYPES: frozenset[str] = frozenset({"temporal-reasoning", "knowledge-update"})


# ── LMEQuestion — one prepared LongMemEval question + its per-question corpus ────────────────────────
@dataclass
class LMEQuestion:
    """One prepared LongMemEval question. ``corpus_dir`` holds the ~48 session docs written for THIS
    question (one brain per question); ``gold_session_slugs`` are the corpus filenames of the gold
    ``answer_session_ids`` (empty for an abstention item — the fact is not in the haystack)."""

    question_id: str
    question_type: str
    question: str
    answer: str
    question_date: str
    is_abstention: bool = False
    gold_session_slugs: list[str] = field(default_factory=list)
    corpus_dir: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "LMEQuestion":
        names = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in names})


# ── conversation → doc / stable per-(question, session) slug ────────────────────────────────────────
def _session_doc(date: str, turns: list[dict]) -> str:
    """Render one session as a Markdown doc with the DATE inlined in the header (stoa has no native
    doc-date field — the timestamp MUST live in the text for temporal/knowledge-update questions), then
    each turn as ``**{role}:** {content}`` separated by blank lines."""
    header = f"# Conversation on {date}"
    blocks = [f"**{t.get('role', '')}:** {t.get('content', '')}" for t in turns]
    return header + "\n\n" + "\n\n".join(blocks) + "\n"


def _slug_part(s: str) -> str:
    """A filesystem-safe lowercase-hyphen fragment of ``s`` (never empty)."""
    frag = re.sub(r"[^a-z0-9]+", "-", (s or "").casefold()).strip("-")
    return frag or "x"


def _session_slug(question_id: str, session_id: str) -> str:
    """Stable corpus filename for a (question, session): ``<qid>-<sid>-<hash8>.md``.

    Pure function of ``(question_id, session_id)`` and NAMESPACED by ``question_id`` (both the readable
    prefix and the hash), so per-question corpora never collide and the slug written for a gold session
    EQUALS the label placed in ``gold_session_slugs`` (gold-slug integrity for recall scoring)."""
    digest = hashlib.sha1(f"{question_id}::{session_id}".encode("utf-8")).hexdigest()[:8]
    return f"{_slug_part(question_id)}-{_slug_part(session_id)}-{digest}.md"


# ── deterministic stratified sampling ───────────────────────────────────────────────────────────────
def _is_abs(inst: dict) -> bool:
    return str(inst.get("question_id", "")).endswith("_abs")


def _proportional_sample(data: list[dict], n: int, seed: int) -> list[dict]:
    """Proportionally stratified (by ``question_type``), seed-deterministic sample of ``n`` instances —
    largest-remainder (Hamilton) quota per type, then a seeded shuffle within each type. ``n >= len``
    returns all. Result ordered by question_id for a stable downstream build."""
    total = len(data)
    if n >= total:
        return sorted(data, key=lambda d: d["question_id"])
    groups: dict[str, list[dict]] = {}
    for d in data:
        groups.setdefault(d["question_type"], []).append(d)
    strata = sorted(groups)
    exact = {s: n * len(groups[s]) / total for s in strata}
    quotas = {s: int(math.floor(exact[s])) for s in strata}
    for s in sorted(strata, key=lambda s: (-(exact[s] - quotas[s]), s))[: n - sum(quotas.values())]:
        quotas[s] += 1
    rng = random.Random(seed)
    chosen: list[dict] = []
    for s in strata:
        group = sorted(groups[s], key=lambda d: d["question_id"])
        idxs = list(range(len(group)))
        rng.shuffle(idxs)
        chosen.extend(group[i] for i in sorted(idxs[: min(quotas[s], len(group))]))
    return sorted(chosen, key=lambda d: d["question_id"])


def _weighted_sample(data: list[dict], weights: dict[str, int], seed: int) -> list[dict]:
    """Draw ``weights[key]`` instances from each stratum (deterministic; clamped to availability).

    ``key == 'abstention'`` draws from the ``_abs`` pool; any other key names a ``question_type`` and
    draws from its NON-abstention pool (so an ``_abs`` item is never double-counted across strata).
    A seeded shuffle picks within each (id-sorted) pool. Result ordered by question_id."""
    rng = random.Random(seed)
    chosen: list[dict] = []
    seen: set[str] = set()
    for key in sorted(weights):
        if key == "abstention":
            pool = [d for d in data if _is_abs(d)]
        else:
            pool = [d for d in data if d["question_type"] == key and not _is_abs(d)]
        pool = [d for d in sorted(pool, key=lambda d: d["question_id"])
                if d["question_id"] not in seen]
        idxs = list(range(len(pool)))
        rng.shuffle(idxs)
        for i in sorted(idxs[: min(int(weights[key]), len(pool))]):
            chosen.append(pool[i])
            seen.add(pool[i]["question_id"])
    return sorted(chosen, key=lambda d: d["question_id"])


def prepare_longmemeval(*, src_json: str, n: int, seed: int, out_root: str,
                        weights: dict[str, int] | None = None) -> list[LMEQuestion]:
    """Prepare a LongMemEval bench slice: deterministically stratified-sample ``n`` questions from
    ``src_json``, write each question's haystack sessions to ``{out_root}/{qid}/corpus/{slug}.md`` (one
    doc per session, date inlined), and return the :class:`LMEQuestion` list (also persisted to
    ``{out_root}/manifest.json``).

    ``weights`` (e.g. ``{'temporal-reasoning': N, 'knowledge-update': N, 'abstention': N}``) draws that
    many per stratum (clamped); ``None`` samples proportionally across ``question_type``. For each
    sampled question ``gold_session_slugs`` = the slugs of its ``answer_session_ids`` present in the
    haystack (empty for an abstention item), and ``is_abstention`` = id ends ``_abs``."""
    with open(src_json, encoding="utf-8") as fh:
        data = json.load(fh)

    sampled = (_weighted_sample(data, weights, seed) if weights
               else _proportional_sample(data, n, seed))

    questions: list[LMEQuestion] = []
    for inst in sampled:
        qid = inst["question_id"]
        corpus_dir = os.path.join(out_root, qid, "corpus")
        os.makedirs(corpus_dir, exist_ok=True)
        slug_by_session: dict[str, str] = {}
        for sid, date, turns in zip(inst["haystack_session_ids"], inst["haystack_dates"],
                                    inst["haystack_sessions"]):
            slug = _session_slug(qid, sid)
            slug_by_session[sid] = slug
            with open(os.path.join(corpus_dir, slug), "w", encoding="utf-8") as fh:
                fh.write(_session_doc(date, turns))
        is_abs = _is_abs(inst)
        gold = ([] if is_abs
                else [slug_by_session[sid] for sid in inst.get("answer_session_ids", [])
                      if sid in slug_by_session])
        questions.append(LMEQuestion(
            question_id=qid, question_type=inst["question_type"], question=inst["question"],
            answer=inst.get("answer", ""), question_date=inst.get("question_date", ""),
            is_abstention=is_abs, gold_session_slugs=gold, corpus_dir=corpus_dir))

    os.makedirs(out_root, exist_ok=True)
    manifest = {"n": len(questions), "seed": seed, "weights": weights,
                "questions": [q.to_dict() for q in questions]}
    with open(os.path.join(out_root, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, sort_keys=True)
    return questions


# ── LMEQuestion → EvalQuery ─────────────────────────────────────────────────────────────────────────
def _lme_eval_query(q: LMEQuestion) -> EvalQuery:
    """Adapt a :class:`LMEQuestion` to the reused :class:`EvalQuery` the scorer consumes.

    For temporal-reasoning / knowledge-update questions the ``question_date`` is prefixed as date context
    (``As of <date>: ...``) so the "now" reaches the reader. Abstention items get ``no_answer_expected``
    and a BLANK gold answer (so the CRAG scorer rewards a decline, not a match). Multi-session questions
    are flagged multi_hop (scored with All-Recall)."""
    question = (f"As of {q.question_date}: {q.question}"
                if q.question_type in _DATE_PREFIXED_TYPES else q.question)
    return EvalQuery(
        id=q.question_id,
        question=question,
        content_type="conversation",
        answer="" if q.is_abstention else q.answer,
        answer_aliases=[],
        relevant_source_ids=list(q.gold_session_slugs),
        no_answer_expected=q.is_abstention,
        multi_hop=(q.question_type == "multi-session"),
    )


# ── RUN — per-question ingest + 4-arm score into one shared JSONL (resumable) ────────────────────────
def run_longmemeval(*, factory, settings: Settings, llm, questions: list[LMEQuestion], out_root: str,
                    arms: tuple[str, ...] = _ARMS, seed_k: int = 10, pace_s: float = 0.0,
                    max_questions: int | None = None, _sleep=time.sleep) -> None:
    """Run the LongMemEval benchmark — ONE BRAIN PER QUESTION — into ``{out_root}/rows.jsonl`` (resumable).

    For each question (bounded by ``max_questions`` PROCESSED this invocation; a question whose every
    (question_id, arm) pair is already in the JSONL is skipped): (1) ``phase1_ingest`` durably ingests
    that question's ``corpus_dir`` into its OWN brain ``lme-<qid>`` under
    ``{out_root}/{qid}/ingest_checkpoint.json`` (resumable); (2) reconstruct the duck-typed ``corpus``
    from the checkpoint; (3) score each PENDING arm inside a FRESH ``session_scope`` with the shipped
    bounded retry/backoff via ``score_dataset_query``, stamp ``row.dataset`` with the question_type
    CATEGORY, and append the row (durable). A retry-exhausted/fatal arm is written as an error row so the
    pair is marked done. ``_sleep(pace_s)`` paces between arms."""
    os.makedirs(out_root, exist_ok=True)
    jsonl_path = os.path.join(out_root, "rows.jsonl")
    done = scored_pairs(jsonl_path)
    arm_settings: dict[str, Settings | None] = {
        "closed_book": None,
        "naive": naive_settings(settings),
        "stoa": stoa_settings(settings),
        "iterative": None,
    }
    attempts_cap = settings.ingest_max_attempts

    processed = 0
    for q in questions:
        if all((q.question_id, arm) in done for arm in arms):
            continue                           # every pair already scored — skip (resume)
        if max_questions is not None and processed >= max_questions:
            return                             # this invocation's slice is full — leave rest for resume
        processed += 1

        # (1) per-question durable resumable ingest into its OWN brain.
        checkpoint_path = os.path.join(out_root, q.question_id, "ingest_checkpoint.json")
        ckpt = batch_run.phase1_ingest(
            factory=factory, settings=settings, llm=llm, corpus_dir=q.corpus_dir,
            checkpoint_path=checkpoint_path, brain_name=f"lme-{q.question_id}",
            pace_s=pace_s, _sleep=_sleep)
        # (2) duck-typed corpus from the checkpoint.
        corpus = SimpleNamespace(brain_id=uuid.UUID(ckpt.brain_id),
                                 source_id_by_label=ckpt.source_id_by_label)
        eq = _lme_eval_query(q)

        # (3) score each pending arm.
        for arm in arms:
            if (q.question_id, arm) in done:
                continue
            t0 = time.monotonic()
            row: DatasetRow | None = None
            for attempt in range(1, attempts_cap + 1):
                try:
                    with session_scope(factory) as s:
                        row = score_dataset_query(session=s, settings=settings, arm=arm,
                                                  arm_settings=arm_settings.get(arm), llm=llm,
                                                  q=eq, corpus=corpus, seed_k=seed_k)
                    break
                except Exception as exc:
                    if is_recoverable(exc) and attempt < attempts_cap:
                        _sleep(backoff_delay(attempt - 1, base=settings.ingest_retry_backoff_base,
                                             cap=settings.ingest_retry_backoff_cap))
                        print(f"  ~ lme score: retry {attempt}/{attempts_cap} "
                              f"for {q.question_id}/{arm}: {exc}")
                        continue
                    row = _dataset_error_row(q.question_type, eq, arm, exc)
                    break
            row.dataset = q.question_type      # carry the CATEGORY (question_type) on the reused field
            row.wall_ms = (time.monotonic() - t0) * 1000.0
            append_row(jsonl_path, row)
            done.add((q.question_id, arm))
            print(f"  · lme score {arm:11s} {q.question_id}: {row.wall_ms:6.0f}ms"
                  + (f"  ERROR {row.error}" if row.error else ""))
            _sleep(pace_s)


# ── REPORT — pure aggregation (group by question_type + overall) + abstention + render ───────────────
def _clusters_by_query(rows: list[DatasetRow]) -> list[str]:
    """Bootstrap cluster id per row = ``query_id`` (each LongMemEval question owns its own haystack, so a
    question is the natural correlation block)."""
    return [r.query_id for r in rows]


def _aggregate_group(rows: list[DatasetRow], *, baseline: str = "naive", variant: str = "stoa",
                     cluster_seed: int = 12345) -> dict:
    """Aggregate a set of rows (mixed arms) into ``{n, arms, paired, mcnemar}``.

    Per arm: a clustered-bootstrap mean+CI for every metric in ``_LME_METRICS`` (clustered by query_id)
    + a cost distribution. Headline: the paired ``variant``-vs-``baseline`` comparison for each metric in
    ``_LME_HEADLINE`` (clustered paired-diff CI + randomization test) with Holm–Bonferroni across the
    family, plus a McNemar test on the EM-correct binary."""
    by_arm: dict[str, list[DatasetRow]] = {}
    for r in rows:
        by_arm.setdefault(r.arm, []).append(r)
    arms_present = [a for a in _ARMS if a in by_arm] + [a for a in by_arm if a not in _ARMS]

    arms_out: dict[str, dict] = {}
    for arm in arms_present:
        arm_rows = by_arm[arm]
        clusters = _clusters_by_query(arm_rows)
        metrics_out = {m: mean_ci([getattr(r, m) for r in arm_rows], clusters, seed=cluster_seed)
                       for m in _LME_METRICS}
        cost_out = {fld: {"mean": _mean([getattr(r, fld) for r in arm_rows]),
                          "median": _median([getattr(r, fld) for r in arm_rows]),
                          "p90": _p90([getattr(r, fld) for r in arm_rows])}
                    for fld in _COST}
        arms_out[arm] = {"n": len(arm_rows), "metrics": metrics_out, "cost": cost_out}

    paired_out: dict[str, dict] = {}
    mcnemar_out: dict = {"b_fixed": 0, "b_broke": 0, "n_discordant": 0, "p_value": math.nan}
    base_rows = {r.query_id: r for r in by_arm.get(baseline, [])}
    var_rows = {r.query_id: r for r in by_arm.get(variant, [])}
    common = sorted(set(base_rows) & set(var_rows))
    if common:
        cluster_ids = list(common)
        pvals: dict[str, float] = {}
        for metric in _LME_HEADLINE:
            a_vals = [getattr(base_rows[q], metric) for q in common]
            b_vals = [getattr(var_rows[q], metric) for q in common]
            diff = paired_diff_ci(a_vals, b_vals, cluster_ids, seed=cluster_seed)
            rand = randomization_test(a_vals, b_vals, cluster_ids, seed=cluster_seed)
            paired_out[metric] = {"mean_diff": diff["mean_diff"], "lo": diff["lo"], "hi": diff["hi"],
                                  "n": diff["n"], "observed_diff": rand["observed_diff"],
                                  "p_value": rand["p_value"]}
            pvals[metric] = rand["p_value"]
        holm = holm_bonferroni({m: p for m, p in pvals.items() if not _is_nan(p)})
        for metric in _LME_HEADLINE:
            h = holm.get(metric)
            paired_out[metric]["holm_p"] = h["p_adjusted"] if h else math.nan
            paired_out[metric]["holm_reject"] = bool(h["reject"]) if h else False
        mcnemar_out = mcnemar_pass([base_rows[q].answer_em == 1.0 for q in common],
                                   [var_rows[q].answer_em == 1.0 for q in common])

    return {"n": len(rows), "arms": arms_out, "paired": paired_out, "mcnemar": mcnemar_out}


def report_longmemeval(*, out_root: str, questions: list[LMEQuestion]) -> dict:
    """PURE report over ``{out_root}/rows.jsonl``: aggregate BY question_type (the ``.dataset`` field)
    AND overall (per-arm CIs + paired stoa-vs-naive + McNemar), and — SEPARATELY — abstention accuracy.

    Abstention accuracy: for the ``_abs`` questions (from ``questions``), a row is a CORRECT abstention
    iff it declined (CRAG truthfulness == 0); ``accuracy`` per arm is that fraction. No DB/LLM/network;
    all NaN → null in the returned dict."""
    jsonl_path = os.path.join(out_root, "rows.jsonl")
    rows = load_rows(jsonl_path)

    by_type: dict[str, list[DatasetRow]] = {}
    for r in rows:
        by_type.setdefault(r.dataset, []).append(r)

    result = {
        "n_rows": len(rows),
        "arms": [a for a in _ARMS if any(r.arm == a for r in rows)]
                + sorted({r.arm for r in rows} - set(_ARMS)),
        "by_type": {qtype: _aggregate_group(trows) for qtype, trows in sorted(by_type.items())},
        "overall": _aggregate_group(rows),
        "abstention": _abstention_block(rows, questions),
    }
    return _json_safe(result)


def _abstention_block(rows: list[DatasetRow], questions: list[LMEQuestion]) -> dict:
    """Per-arm abstention accuracy over the ``_abs`` questions: correct == declined (truthfulness == 0)."""
    abs_ids = {q.question_id for q in questions if q.is_abstention}
    abs_rows = [r for r in rows if r.query_id in abs_ids]
    by_arm: dict[str, dict] = {}
    for arm in ([a for a in _ARMS if any(r.arm == a for r in abs_rows)]
                + sorted({r.arm for r in abs_rows} - set(_ARMS))):
        arm_rows = [r for r in abs_rows if r.arm == arm]
        declined = sum(1 for r in arm_rows if (not _is_nan(r.truthfulness)) and r.truthfulness == 0.0)
        by_arm[arm] = {"n": len(arm_rows), "declined": declined,
                       "accuracy": (declined / len(arm_rows)) if arm_rows else math.nan}
    return {"n_questions": len(abs_ids), "by_arm": by_arm}


# ── render ──────────────────────────────────────────────────────────────────────────────────────────
def _fmt(v) -> str:
    if v is None or _is_nan(v):
        return "n/a"
    return f"{float(v):.2f}"


def _cell(arm_entry: dict) -> str:
    """One (type, arm) cell: ``f1 mean [lo, hi]`` + a truthfulness (CRAG) sub-line."""
    m = arm_entry["metrics"]
    f1, tr = m["answer_f1"], m["truthfulness"]
    return (f"f1 {_fmt(f1['mean'])} [{_fmt(f1['lo'])}, {_fmt(f1['hi'])}]<br>"
            f"truthfulness {_fmt(tr['mean'])}")


def render_longmemeval(result: dict) -> str:
    """Render the LongMemEval report as Markdown: a per-question-type × arm table (answer_f1 [CI] + a
    truthfulness line), an overall row, an abstention block, and an overall cost table."""
    arms = result["arms"]
    lines: list[str] = []
    lines.append("# LongMemEval long-term-memory benchmark")
    lines.append("")
    lines.append(f"arms: {', '.join(arms)}  ·  rows: {result['n_rows']}")
    lines.append("")

    # ---- per-question-type × arm (answer_f1 [CI] + truthfulness) -----------------------------------
    lines.append("## Per-question-type (answer_f1 [95% CI] · truthfulness (CRAG))")
    lines.append("")
    lines.append("| question_type | " + " | ".join(arms) + " |")
    lines.append("|" + "---|" * (len(arms) + 1))
    for qtype in sorted(result["by_type"]):
        g = result["by_type"][qtype]["arms"]
        cells = [_cell(g[arm]) if arm in g else "n/a" for arm in arms]
        lines.append(f"| {qtype} | " + " | ".join(cells) + " |")
    ov = result["overall"]["arms"]
    ov_cells = [_cell(ov[arm]) if arm in ov else "n/a" for arm in arms]
    lines.append(f"| **overall** | " + " | ".join(ov_cells) + " |")
    lines.append("")

    # ---- paired significance (overall, stoa vs naive) ----------------------------------------------
    lines.append("## Paired significance overall (stoa vs naive)")
    lines.append("")
    lines.append("| metric | Δ (mean_diff) | 95% CI | randomization p | Holm-adj p | reject |")
    lines.append("|---|---|---|---|---|---|")
    for metric in _LME_HEADLINE:
        p = result["overall"]["paired"].get(metric)
        label = _METRIC_LABELS.get(metric, metric)
        if not p:
            lines.append(f"| {label} | n/a | n/a | n/a | n/a | n/a |")
            continue
        ci = f"[{_fmt(p.get('lo'))}, {_fmt(p.get('hi'))}]"
        lines.append(f"| {label} | {_fmt(p.get('mean_diff'))} | {ci} | {_fmt(p.get('p_value'))} | "
                     f"{_fmt(p.get('holm_p'))} | {'yes' if p.get('holm_reject') else 'no'} |")
    mc = result["overall"]["mcnemar"]
    lines.append("")
    lines.append(f"McNemar (EM-correct, stoa vs naive): b_fixed={mc['b_fixed']}, "
                 f"b_broke={mc['b_broke']}, n_discordant={mc['n_discordant']}, p={_fmt(mc['p_value'])}")
    lines.append("")

    # ---- abstention (correct = declined) -----------------------------------------------------------
    ab = result["abstention"]
    lines.append("## Abstention (correct = declined; CRAG truthfulness == 0)")
    lines.append("")
    lines.append(f"abstention questions: {ab['n_questions']}")
    lines.append("")
    lines.append("| arm | n | declined | accuracy |")
    lines.append("|---|---|---|---|")
    for arm, e in ab["by_arm"].items():
        lines.append(f"| {arm} | {e['n']} | {e['declined']} | {_fmt(e['accuracy'])} |")
    lines.append("")

    # ---- overall cost ------------------------------------------------------------------------------
    lines.append("## Cost (per query: mean / median / p90) — overall")
    lines.append("")
    lines.append("| arm | " + " | ".join(_COST) + " |")
    lines.append("|" + "---|" * (len(_COST) + 1))
    for arm in arms:
        entry = ov.get(arm)
        if not entry:
            continue
        cells = []
        for fld in _COST:
            c = entry["cost"][fld]
            cells.append(f"{_fmt(c['mean'])} / {_fmt(c['median'])} / {_fmt(c['p90'])}")
        lines.append(f"| {arm} | " + " | ".join(cells) + " |")
    lines.append("")
    return "\n".join(lines)


# ── CLI entry point ─────────────────────────────────────────────────────────────────────────────────
def _parse_weights(spec: str | None) -> dict[str, int] | None:
    """Parse ``--weights`` (``temporal-reasoning=4,knowledge-update=4,abstention=3``) → dict, or None."""
    if not spec:
        return None
    out: dict[str, int] = {}
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        key, _, val = part.partition("=")
        out[key.strip()] = int(val)
    return out


def main(argv: list[str] | None = None) -> int:
    """Drive the requested phase(s) for a LongMemEval run. Builds ``Settings()`` from the environment, a
    session factory, and the configured LLM; state lives under ``--out-root``."""
    ap = argparse.ArgumentParser(
        prog="stoa-bench-longmemeval",
        description="LongMemEval memory benchmark: prep → per-question ingest + 4-arm score → report.")
    ap.add_argument("--src", default="eval/bench_cache/longmemeval_s_cleaned.json",
                    help="the cleaned LongMemEval-S json (500 questions)")
    ap.add_argument("--n", type=int, default=50, help="number of questions to sample (proportional)")
    ap.add_argument("--seed", type=int, default=7, help="sampling seed (deterministic)")
    ap.add_argument("--out-root", required=True,
                    help="dir holding {qid}/corpus + {qid}/ingest_checkpoint.json + rows.jsonl + manifest")
    ap.add_argument("--phase", choices=["prep", "run", "report", "all"], default="all")
    ap.add_argument("--pace", type=float, default=0.0, help="seconds to sleep between units")
    ap.add_argument("--max-questions", type=int, default=None,
                    help="bound the questions PROCESSED this invocation (resumable slicing)")
    ap.add_argument("--weights", default=None,
                    help="stratum counts, e.g. 'temporal-reasoning=4,knowledge-update=4,abstention=3'")
    ap.add_argument("--save", default=None, help="write the report JSON to this path")
    args = ap.parse_args(argv)

    settings = Settings()
    factory = make_session_factory(settings)
    llm = get_llm(settings)
    weights = _parse_weights(args.weights)

    out_root = args.out_root
    Path(out_root).mkdir(parents=True, exist_ok=True)

    questions: list[LMEQuestion]
    if args.phase in ("prep", "all"):
        questions = prepare_longmemeval(src_json=args.src, n=args.n, seed=args.seed,
                                        out_root=out_root, weights=weights)
    else:
        manifest = json.load(open(os.path.join(out_root, "manifest.json"), encoding="utf-8"))
        questions = [LMEQuestion.from_dict(d) for d in manifest["questions"]]

    if args.phase in ("run", "all"):
        run_longmemeval(factory=factory, settings=settings, llm=llm, questions=questions,
                        out_root=out_root, pace_s=args.pace, max_questions=args.max_questions)

    if args.phase in ("report", "all"):
        result = report_longmemeval(out_root=out_root, questions=questions)
        print(render_longmemeval(result))
        if args.save:
            with open(args.save, "w", encoding="utf-8") as fh:
                json.dump(result, fh, indent=2)
            print(f"  · wrote {args.save}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
