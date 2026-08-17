"""RESUMABLE, DURABLE, PACED batch runner for the honest benchmark.

WHY this exists (vs ``runner.run_bench``): ``run_bench`` drives the ENTIRE benchmark inside ONE
``session_scope`` transaction (ingest the corpus + score every arm), committing only when the whole run
finishes. On the real medium corpus (~107 docs) that single-transaction shape is fragile in exactly two
ways this module fixes WITHOUT touching any engine code:

* **Durability.** Because nothing commits until the end, a mid-run kill (a background-job wall-clock cap,
  an OOM, a process death) rolls back ALL ingest — the next attempt re-ingests every doc from scratch and
  re-incurs the throttling that likely killed it. This module ingests each doc inside its OWN
  ``session_scope`` (one commit per doc), and appends each scored ``(query, arm)`` row to an on-disk JSONL
  the instant it is produced. A kill now loses at most the single in-flight unit; everything already
  durable is skipped on resume (the "already ingested" set is read AUTHORITATIVELY from the DB, and scored
  pairs are read from the JSONL).
* **Throttling / pacing.** One-shot ingest fires ~200+ rapid provider calls; sustained throttling can
  exhaust ``ingest_max_attempts`` for some docs (silently changing the committed corpus) or drag the run
  past a wall-clock cap. This module sleeps a configurable ``pace_s`` between units to proactively dodge
  throttling, retries recoverable failures with the shipped full-jitter backoff, and bounds a single
  invocation with ``max_docs`` / ``max_pairs`` (so a long run can be sliced into short, resumable jobs).

Everything measured is IDENTICAL to ``run_bench``: it calls the SAME shipped seams
(``ingest``/``_score_bench_query``/``honesty_gate``/``build_report``/``render_bench_markdown``/the retry
classifier) so the numbers are directly comparable to the one-shot path. ZERO core-engine edits — this is
an additive module + its tests only.

State lives in a ``--state-dir``: ``ingest_checkpoint.json`` (the persistent brain id + the label->source
map + ingest bookkeeping) and ``rows.jsonl`` (one scored ``BenchRow`` per line). Phase 3 is pure — it
loads the JSONL, applies the honesty gate, and renders BOTH a GATED (headline) and an UNGATED (full)
report so there is no cherry-picking."""
from __future__ import annotations

import argparse
import dataclasses
import json
import math
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

from stoa.config import Settings
from stoa.db import make_session_factory, session_scope
from stoa.eval.bench.arms import naive_settings, stoa_settings
from stoa.eval.bench.report import (
    BenchReport,
    BenchRow,
    build_report,
    render_bench_markdown,
    to_json,
)
# _score_bench_query / _error_row are imported as MODULE GLOBALS (not via the runner module object) so a
# test can `monkeypatch.setattr(batch_run, "_score_bench_query", ...)` and have this module call the
# patched one — exactly how test_bench_runner.py patches `runner.retrieve`. `honesty_gate` is the SAME
# pure gate run_bench uses, so the gated subset is identical across the two paths.
from stoa.eval.bench.runner import _error_row, _score_bench_query, honesty_gate
from stoa.eval.corpus import _is_corpus_file  # the identical corpus-file filter run_bench uses
from stoa.eval.fixtures import EvalQuery, EvalSet, load_eval_set
# `ingest` is imported as a module global for the same monkeypatch reason (test 4 wraps it).
from stoa.ingest.pipeline import ingest
from stoa.ingest.retry import backoff_delay, is_recoverable
from stoa.models import Source
from stoa.providers.document import get_converter
from stoa.providers.llm import get_llm
from stoa.providers.models import default_embedder
from stoa.providers.storage import get_storage
from stoa.repository import create_brain

# The arm order phase 2 scores + phase 3 groups by (matches run_bench's _ARMS / the report's arm order).
_ARMS: tuple[str, ...] = ("closed_book", "naive", "stoa")

# The float-metric field names on BenchRow — exactly those whose dataclass default is a float (all NaN
# sentinels). These are the fields that round-trip NaN <-> JSON null; ints (crag), bools, and strings pass
# through unchanged. Computed from the dataclass so it can never drift from report.BenchRow.
_FLOAT_FIELDS: frozenset[str] = frozenset(
    f.name for f in dataclasses.fields(BenchRow) if isinstance(f.default, float)
)


# ── PHASE-1 checkpoint (persistent brain + ingest bookkeeping) ──────────────────────────────────────
@dataclass
class IngestCheckpoint:
    """The durable phase-1 state, serialized to ``ingest_checkpoint.json``.

    ``brain_id`` is the persistent corpus brain (created ONCE, reused on every resume). ``source_id_by_label``
    is the filename->Source-uuid map rebuilt from the DB at the end of each phase-1 invocation (the duck-typed
    ``corpus`` phase 2 reads). ``ingested`` is the loud list of docs committed; ``skipped`` records each doc
    that could not be ingested — ``{"file", "reason"}`` where reason is "exhausted retries" (transient, gave
    up) or "fatal" (won't fix on retry) — so a differing corpus is never silent.
    """

    brain_id: str | None = None
    brain_name: str = ""
    corpus_dir: str = ""
    source_id_by_label: dict[str, str] = field(default_factory=dict)
    ingested: list[str] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "brain_id": self.brain_id,
            "brain_name": self.brain_name,
            "corpus_dir": self.corpus_dir,
            "source_id_by_label": dict(self.source_id_by_label),
            "ingested": list(self.ingested),
            "skipped": list(self.skipped),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "IngestCheckpoint":
        return cls(
            brain_id=d.get("brain_id"),
            brain_name=d.get("brain_name", ""),
            corpus_dir=d.get("corpus_dir", ""),
            source_id_by_label=dict(d.get("source_id_by_label") or {}),
            ingested=list(d.get("ingested") or []),
            skipped=list(d.get("skipped") or []),
        )


def load_checkpoint(path: str) -> IngestCheckpoint:
    """Load the checkpoint at ``path``; a missing file yields a FRESH empty checkpoint (first run)."""
    if not os.path.exists(path):
        return IngestCheckpoint()
    with open(path) as fh:
        return IngestCheckpoint.from_dict(json.load(fh))


def save_checkpoint(path: str, ckpt: IngestCheckpoint) -> None:
    """Persist ``ckpt`` to ``path`` ATOMICALLY: write ``path + '.tmp'`` then ``os.replace`` it into place,
    so a crash mid-write can never leave a half-written (unparseable) checkpoint — the old one survives
    until the new one is complete."""
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(ckpt.to_dict(), fh, indent=2)
    os.replace(tmp, path)


def phase1_ingest(*, factory, settings: Settings, llm, corpus_dir: str, checkpoint_path: str,
                  brain_name: str = "bench-corpus-persist", pace_s: float = 0.0,
                  max_docs: int | None = None, _sleep=time.sleep) -> IngestCheckpoint:
    """PHASE 1 — durable, paced, resumable ingest of ``corpus_dir`` into ONE persistent, COMMITTED brain.

    On the first call the persistent brain is created (default embedder) inside its own ``session_scope``
    and COMMITTED, and its id is checkpointed; every resume reuses that ``brain_id``. The authoritative
    "already ingested" set is the collection of ``Source.title`` on that brain read from the DB (not just
    the checkpoint — after a crash the DB is the source of truth). For each NOT-yet-ingested corpus file
    (bounded per invocation by ``max_docs``) the doc is ingested inside its OWN ``session_scope`` so it
    commits independently (durable). A RECOVERABLE per-doc failure (a Bedrock blip) is retried with the
    shipped full-jitter backoff, each attempt taking a FRESH ``session_scope`` (a rolled-back one is
    spent); a fatal or retry-exhausted doc is recorded in ``ckpt.skipped`` (loud), never silently dropped.
    ``_sleep(pace_s)`` between docs proactively dodges throttling. The checkpoint is saved after every doc
    (so a kill loses at most the in-flight doc), and at the end ``source_id_by_label`` is rebuilt from the
    DB and saved. Idempotent: re-running a fully-ingested corpus is a no-op (no duplicate sources).
    """
    ckpt = load_checkpoint(checkpoint_path)

    # 1) Persistent brain — created ONCE + committed, reused on resume. Capture the id INSIDE the txn
    #    (after flush) so we never touch a detached instance post-close.
    if not ckpt.brain_id:
        model, dim = default_embedder(settings)
        with session_scope(factory) as s:
            # Snapshot the instance-default reranker (settings.model_reranker, from STOA_MODEL_RERANKER)
            # onto the brain at creation, so the stoa arm exercises the FULL engine (incl. reranker) with
            # no post-hoc UPDATE. Empty/None → no reranker (unchanged default; tests set none).
            brain = create_brain(s, name=brain_name, description="persistent bench corpus",
                                 embed_model_id=model, embed_dim=dim,
                                 reranker_model_id=settings.model_reranker or "")
            s.flush()
            ckpt.brain_id = str(brain.id)
        ckpt.brain_name = brain_name
        ckpt.corpus_dir = corpus_dir
        save_checkpoint(checkpoint_path, ckpt)
        print(f"  · bench ingest: created persistent brain {ckpt.brain_id}")
    brain_uuid = uuid.UUID(ckpt.brain_id)

    # 2) Authoritative already-ingested set from the DB (a crash-safe resume can't trust the checkpoint
    #    alone; the committed Sources are the truth).
    with session_scope(factory) as s:
        already = {title for (title,) in
                   s.query(Source.title).filter_by(brain_id=brain_uuid).all()}

    storage = get_storage(settings)
    converter = get_converter(settings)
    attempts_cap = settings.ingest_max_attempts
    processed = 0
    for path in sorted(Path(corpus_dir).iterdir()):
        if not _is_corpus_file(path):
            continue
        if path.name in already:
            continue                       # durable already — skip (idempotent / resume)
        if max_docs is not None and processed >= max_docs:
            break                          # this invocation's slice is full — leave the rest for resume
        processed += 1
        # clear any stale skipped-record for this file (a prior transient failure we're re-attempting)
        ckpt.skipped = [e for e in ckpt.skipped if e.get("file") != path.name]

        # Bounded retry: each attempt opens its OWN session_scope (commits on clean exit / rolls back +
        # re-raises on error), so a failed attempt leaves no partial write and the next attempt is clean.
        for attempt in range(1, attempts_cap + 1):
            try:
                with session_scope(factory) as s:
                    ingest(session=s, settings=settings, storage=storage, converter=converter,
                           llm=llm, brain_id=brain_uuid, filename=path.name,
                           raw_bytes=path.read_bytes(), context_note="", denoise=False, mode="auto")
                    s.flush()
                # session_scope committed on clean exit — the doc is now durable.
                if path.name not in ckpt.ingested:
                    ckpt.ingested.append(path.name)
                print(f"  · bench ingest {path.name}: ok")
                break
            except Exception as exc:       # one doc's failure must never sink the batch
                if is_recoverable(exc) and attempt < attempts_cap:
                    _sleep(backoff_delay(attempt - 1, base=settings.ingest_retry_backoff_base,
                                         cap=settings.ingest_retry_backoff_cap))
                    print(f"  ~ bench ingest: retry {attempt}/{attempts_cap} for {path.name}: {exc}")
                    continue
                reason = "exhausted retries" if is_recoverable(exc) else "fatal"
                ckpt.skipped.append({"file": path.name, "reason": reason})
                print(f"  ! bench ingest: skipped {path.name} ({reason}): {exc}")
                break

        _sleep(pace_s)                     # pace between docs (throttle-dodge; default 0.0)
        save_checkpoint(checkpoint_path, ckpt)   # durable after each doc

    # 3) Rebuild the authoritative label->source-id map from the DB (used by phase 2's duck-typed corpus).
    with session_scope(factory) as s:
        ckpt.source_id_by_label = {src.title: str(src.id) for src in
                                   s.query(Source).filter_by(brain_id=brain_uuid).all()}
    save_checkpoint(checkpoint_path, ckpt)
    return ckpt


# ── BenchRow <-> JSON (NaN <-> null on the float metric fields) ─────────────────────────────────────
def benchrow_to_jsonobj(row: BenchRow) -> dict:
    """Convert a ``BenchRow`` to a JSON-safe dict: NaN float-metric fields become ``None`` (JSON null),
    everything else (ints/bools/strings) passes through unchanged — so the emitted line is valid JSON."""
    obj: dict = {}
    for f in dataclasses.fields(BenchRow):
        v = getattr(row, f.name)
        if f.name in _FLOAT_FIELDS and isinstance(v, float) and math.isnan(v):
            obj[f.name] = None
        else:
            obj[f.name] = v
    return obj


def benchrow_from_jsonobj(d: dict) -> BenchRow:
    """Reconstruct a ``BenchRow`` from ``benchrow_to_jsonobj``'s output: ``None`` becomes ``float('nan')``
    for the float-metric fields (the inverse of the null mapping), everything else passes through.
    Unknown keys are ignored so the format tolerates additive row-field growth."""
    names = {f.name for f in dataclasses.fields(BenchRow)}
    kwargs: dict = {}
    for k, v in d.items():
        if k not in names:
            continue
        if k in _FLOAT_FIELDS:
            kwargs[k] = float("nan") if v is None else float(v)
        else:
            kwargs[k] = v
    return BenchRow(**kwargs)


def append_row(jsonl_path: str, row: BenchRow) -> None:
    """Append one ``BenchRow`` as a JSON line (open 'a'). Written the instant a pair is scored, so a kill
    loses at most the single in-flight row."""
    with open(jsonl_path, "a") as fh:
        fh.write(json.dumps(benchrow_to_jsonobj(row)) + "\n")


def load_rows(jsonl_path: str) -> list[BenchRow]:
    """Load every ``BenchRow`` from ``jsonl_path`` (missing file -> [] ; blank lines skipped)."""
    if not os.path.exists(jsonl_path):
        return []
    rows: list[BenchRow] = []
    with open(jsonl_path) as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(benchrow_from_jsonobj(json.loads(line)))
    return rows


def load_rows_by_arm(jsonl_path: str) -> dict[str, list[BenchRow]]:
    """Group the JSONL rows by arm (missing file -> {})."""
    by_arm: dict[str, list[BenchRow]] = {}
    for r in load_rows(jsonl_path):
        by_arm.setdefault(r.arm, []).append(r)
    return by_arm


def scored_pairs(jsonl_path: str) -> set[tuple[str, str]]:
    """The set of ``(query_id, arm)`` pairs already present in the JSONL (error rows count — a pair with a
    recorded error is DONE, never retried forever)."""
    return {(r.query_id, r.arm) for r in load_rows(jsonl_path)}


def pending_pairs(eval_set: EvalSet, done: set[tuple[str, str]]) -> list[tuple[EvalQuery, str]]:
    """The ``(query, arm)`` pairs still to score, in query order x arm order (closed_book, naive, stoa),
    skipping those already ``done``."""
    out: list[tuple[EvalQuery, str]] = []
    for q in eval_set.queries:
        for arm in _ARMS:
            if (q.id, arm) not in done:
                out.append((q, arm))
    return out


def phase2_score(*, factory, settings: Settings, llm, eval_set: EvalSet,
                 checkpoint: IngestCheckpoint, jsonl_path: str, seed_k: int | None = None,
                 f1_threshold: float = 0.6, pace_s: float = 0.0, max_pairs: int | None = None,
                 _sleep=time.sleep) -> None:
    """PHASE 2 — resumable per-(query, arm) scoring into ``jsonl_path`` (reads only; no brain writes).

    Reconstructs a duck-typed ``corpus`` (``SimpleNamespace(brain_id, source_id_by_label)`` — the only two
    attributes ``_score_bench_query`` reads) from the checkpoint, then scores each PENDING pair (arm order
    closed_book -> naive -> stoa, skipping pairs already in the JSONL). Each attempt runs inside a FRESH
    ``session_scope``; a RECOVERABLE failure is retried with the shipped backoff, and a pair that exhausts
    retries (or fails fatally) is written as an ERROR row (identical to run_bench's ``_error_row``) so it
    is marked done and never loops forever. Each row is APPENDED the instant it is produced (durable);
    ``max_pairs`` bounds this invocation and ``_sleep(pace_s)`` throttle-guards between pairs.
    """
    corpus = SimpleNamespace(brain_id=uuid.UUID(checkpoint.brain_id),
                             source_id_by_label=checkpoint.source_id_by_label)
    k = seed_k if seed_k is not None else eval_set.seed_k
    arm_settings: dict[str, Settings | None] = {
        "closed_book": None,
        "naive": naive_settings(settings),
        "stoa": stoa_settings(settings),
    }
    attempts_cap = settings.ingest_max_attempts
    pending = pending_pairs(eval_set, scored_pairs(jsonl_path))

    scored = 0
    for q, arm in pending:
        if max_pairs is not None and scored >= max_pairs:
            break                          # this invocation's slice is full — leave the rest for resume
        scored += 1
        t0 = time.monotonic()
        row: BenchRow | None = None
        for attempt in range(1, attempts_cap + 1):
            try:
                with session_scope(factory) as s:
                    row = _score_bench_query(session=s, arm=arm, arm_settings=arm_settings[arm],
                                             llm=llm, q=q, corpus=corpus, seed_k=k,
                                             f1_threshold=f1_threshold)
                break                      # scored — the read-only txn commits (harmless) and we're done
            except Exception as exc:
                if is_recoverable(exc) and attempt < attempts_cap:
                    _sleep(backoff_delay(attempt - 1, base=settings.ingest_retry_backoff_base,
                                         cap=settings.ingest_retry_backoff_cap))
                    print(f"  ~ bench score: retry {attempt}/{attempts_cap} for {q.id}/{arm}: {exc}")
                    continue
                # exhausted-recoverable OR fatal: record an error row so the pair is marked done.
                row = _error_row(q, arm, exc)
                break
        row.wall_ms = (time.monotonic() - t0) * 1000.0
        append_row(jsonl_path, row)
        print(f"  · bench score {arm:11s} {q.id}: {row.wall_ms:6.0f}ms"
              + (f"  ERROR {row.error}" if row.error else ""))
        _sleep(pace_s)                     # pace between pairs (throttle-dodge; default 0.0)


# ── PHASE 3 — pure gated + ungated report ───────────────────────────────────────────────────────────
@dataclass
class BatchReportResult:
    """The phase-3 result: the honesty ``gate`` decision, the GATED report (headline — the hard subset the
    naive floor genuinely fails) and the UNGATED report (every scored query, no cherry-picking), the total
    row count, and the raw ``rows_by_arm`` (so a caller can inspect individual outcomes, including errors)."""

    gate: object
    gated_report: BenchReport
    ungated_report: BenchReport
    n_rows: int
    rows_by_arm: dict[str, list[BenchRow]] = field(default_factory=dict)


def phase3_report(jsonl_path: str, *, f1_threshold: float = 0.6) -> BatchReportResult:
    """PHASE 3 — pure: load the JSONL rows, run the SAME ``honesty_gate`` over the naive arm run_bench uses,
    build the GATED report over rows whose ``query_id`` survives the gate, and the UNGATED report over ALL
    rows. No DB/LLM/network."""
    rows_by_arm = load_rows_by_arm(jsonl_path)
    gate = honesty_gate(rows_by_arm.get("naive", []), f1_threshold=f1_threshold)
    kept = set(gate.kept_ids)
    gated_rows = {arm: [r for r in rows if r.query_id in kept]
                  for arm, rows in rows_by_arm.items()}
    gated_report = build_report(gated_rows)
    ungated_report = build_report(rows_by_arm)
    n_rows = sum(len(rows) for rows in rows_by_arm.values())
    return BatchReportResult(gate=gate, gated_report=gated_report, ungated_report=ungated_report,
                             n_rows=n_rows, rows_by_arm=rows_by_arm)


def render_batch_report(result: BatchReportResult) -> str:
    """Render a plain-text report: the GATED (headline) section, the UNGATED (full) section, the honesty-
    gate summary (kept/excluded counts + pass_rate_by_bucket), and a per-bucket row-count line."""
    gate = result.gate
    lines: list[str] = []
    lines.append("=" * 80)
    lines.append("GATED (headline — hard subset naive fails)")
    lines.append("=" * 80)
    lines.append(render_bench_markdown(result.gated_report))
    lines.append("")
    lines.append("=" * 80)
    lines.append("UNGATED (full — every scored query, no cherry-picking)")
    lines.append("=" * 80)
    lines.append(render_bench_markdown(result.ungated_report))
    lines.append("")
    lines.append("HONESTY GATE")
    lines.append(f"  kept:     {len(gate.kept_ids)}")
    lines.append(f"  excluded: {len(gate.excluded_ids)}  (too easy — naive floor already solves them)")
    lines.append(f"  pass_rate_by_bucket: {gate.pass_rate_by_bucket}")
    lines.append("")
    bucket_counts: dict[str, int] = {}
    for rows in result.rows_by_arm.values():
        for r in rows:
            bucket_counts[r.bucket] = bucket_counts.get(r.bucket, 0) + 1
    per_bucket = ", ".join(f"{b}={n}" for b, n in sorted(bucket_counts.items()))
    lines.append(f"ROWS: {result.n_rows} total  —  per-bucket: {per_bucket}")
    return "\n".join(lines)


# ── CLI entry point ─────────────────────────────────────────────────────────────────────────────────
def main(argv: list[str] | None = None) -> int:
    """Drive the requested phase(s). Builds ``Settings()`` from the environment, a session factory, and the
    configured LLM; state lives under ``--state-dir`` (``ingest_checkpoint.json`` + ``rows.jsonl``)."""
    ap = argparse.ArgumentParser(
        prog="stoa-bench-batch",
        description="Resumable, durable, paced batch runner for the honest benchmark.")
    ap.add_argument("--phase", choices=["1", "2", "3", "all"], default="all",
                    help="which phase(s) to run (default: all)")
    ap.add_argument("--corpus", default="eval/bench_corpus", help="corpus directory")
    ap.add_argument("--queries", default="eval/queries_bench.yaml", help="bucketed queries.yaml")
    ap.add_argument("--state-dir", required=True,
                    help="dir holding ingest_checkpoint.json + rows.jsonl (durable state)")
    ap.add_argument("--pace", type=float, default=0.0, help="seconds to sleep between units")
    ap.add_argument("--max-docs", type=int, default=None, help="bound phase-1 docs this invocation")
    ap.add_argument("--max-pairs", type=int, default=None, help="bound phase-2 pairs this invocation")
    ap.add_argument("--f1-threshold", type=float, default=0.6, help="answer-correctness F1 gate threshold")
    ap.add_argument("--save", default=None, help="write the phase-3 JSON report to this path")
    args = ap.parse_args(argv)

    settings = Settings()
    factory = make_session_factory(settings)
    llm = get_llm(settings)
    eval_set = load_eval_set(args.queries)

    state = Path(args.state_dir)
    state.mkdir(parents=True, exist_ok=True)
    checkpoint_path = str(state / "ingest_checkpoint.json")
    jsonl_path = str(state / "rows.jsonl")

    if args.phase in ("1", "all"):
        phase1_ingest(factory=factory, settings=settings, llm=llm, corpus_dir=args.corpus,
                      checkpoint_path=checkpoint_path, pace_s=args.pace, max_docs=args.max_docs)

    if args.phase in ("2", "all"):
        ckpt = load_checkpoint(checkpoint_path)
        if not ckpt.brain_id:
            print("  ! phase 2: no ingested brain in the checkpoint — run phase 1 first.")
            return 1
        phase2_score(factory=factory, settings=settings, llm=llm, eval_set=eval_set,
                     checkpoint=ckpt, jsonl_path=jsonl_path, f1_threshold=args.f1_threshold,
                     pace_s=args.pace, max_pairs=args.max_pairs)

    if args.phase in ("3", "all"):
        result = phase3_report(jsonl_path, f1_threshold=args.f1_threshold)
        print(render_batch_report(result))
        if args.save:
            with open(args.save, "w") as fh:
                json.dump({
                    "gated": to_json(result.gated_report),
                    "ungated": to_json(result.ungated_report),
                    "gate": {
                        "kept_ids": result.gate.kept_ids,
                        "excluded_ids": result.gate.excluded_ids,
                        "pass_rate_by_bucket": result.gate.pass_rate_by_bucket,
                    },
                    "n_rows": result.n_rows,
                }, fh, indent=2)
            print(f"  · wrote {args.save}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
