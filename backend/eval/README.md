# stoa retrieval eval harness

A dev-time harness that measures stoa's **actual retrieval approach** — not just that code runs —
so every retrieval change (hybrid seed, reranker, graph traversal, chunking) is **validated before
commit**, paired, and gated, instead of guessed. It runs against a **real provider** because the
`fake` LLM hash-embeds text and therefore can't measure retrieval quality at all.

> Library: `backend/stoa/eval/`. Data (this dir): the committed synthetic corpus + labeled query
> set + baseline.

## Quick start

```bash
cd backend
export STOA_LLM_PROVIDER=bedrock STOA_AWS_REGION=us-west-2 AWS_PROFILE=default
export STOA_DATABASE_URL=postgresql+psycopg://stoa:stoa@localhost:5432/stoa   # docker compose up -d db
uv run alembic upgrade head

# measure one config against the eval set
uv run stoa eval run

# measure + gate against the committed baseline (exit code 2 on regression)
uv run stoa eval run --baseline eval/baseline.json

# regenerate the baseline (review the diff before committing it)
uv run stoa eval run --save-baseline eval/baseline.json

# paired A/B between two configs (e.g. graph walk on vs off) — McNemar diff
uv run stoa eval compare --graph-depth-a 1 --graph-depth-b 0

# point it at YOUR OWN corpus + queries (real docs stay out of git — see .gitignore)
uv run stoa eval run --corpus eval/corpus_local --queries eval/my_queries.yaml
```

The eval also runs as a marker-gated pytest: `RUN_EVAL=1 uv run pytest -m eval` (a small smoke
subset). Without `RUN_EVAL=1` it skips, so `uv run pytest -q` stays fast and green.

## What it measures

Two stages, because stoa is not flat retrieval-augmented generation (RAG) — seeds **gate a graph
walk**, and the maintained graph is what sets stoa apart:

| Metric | Meaning | Role |
|---|---|---|
| **seed recall@k** | of the gold sources, fraction in the top-k **seed chunks** | necessary-but-not-sufficient; a missed seed can't be recovered downstream. Hard-gated. |
| **context recall@k** | gold sources present in the **assembled post-walk context** (seeds + graph) | what the synthesizer actually saw; the walk can recover a missed seed. Hard-gated. |
| **named-thing Hit@1/@3** | when the query *is* a name/alias, does its source rank #1 / top-3 | proves the hybrid lexical arm (exact-term recall). |
| **nDCG@k, MRR** | are the *best* sources near the top | rank quality — what a **reranker** improves. |
| **faithfulness** | answer supported by retrieved context (not hallucinated) | LLM-judged, binary, reported with margin. |
| **answer coverage** | answer contains the expected key facts | LLM-judged vs `expected_answer_points`, reported with margin. |
| **guardrails** | gold source retrieved? answer cited? no-answer query declined? | deterministic pass/fail — safe to gate. |

## The eval set is DATA, not code

`queries.yaml` describes any corpus. Each query:

```yaml
- id: orion-owner
  question: "Who owns the Orion project?"
  content_type: summary                 # per-content-type slice tag (reported, not gated at small n)
  relevant_source_ids: ["orion-launch-summary.md"]   # GOLD — by Source.title (== filename); stable across re-chunking
  expected_answer_points: ["Dana Okafor owns / leads Orion"]
  must_cite: true                        # deterministic guardrail
  # optional axes (omit when N/A):
  # named_thing: title-substring | alias | generic-to-named   → scored by Hit@1/@3
  # graph_dependent: true     → answer NOT findable from query keywords alone (tests the graph walk)
  # no_answer_expected: true  → brain should DECLINE, not confabulate
```

**Label at the SOURCE level, never the chunk level** — re-chunking (a later cycle) then never
invalidates your labels.

## Corpus: synthetic-committed, real-local

- `corpus/` — a small, diverse, **synthetic** corpus (transcript/summary/email/spec/narrative) with
  placeholder entities. Safe to commit; regeneratable; it's where the `graph_dependent` /
  `named_thing` / `no_answer_expected` ground truth is planted (we control it).
- **Real documents** go in `corpus_local/` (gitignored) and are passed via `--corpus` — on-brand for
  local-first; no private data in git.

## The gates

`stoa eval run --baseline` runs four gates and exits 2 if **any** fails (the two below, plus the
**cost/latency** and **answer-quality** gates documented in the next sections):

- **Correctness gate** (labeled, real provider): seed/context recall@k + named-thing Hit@1 +
  must-cite vs the committed `baseline.json`, with a tolerance — **plus per-slice floors** (the
  `spec` content-type slice + the multi-hop slice, the hard sets with headroom). Fine-grained judge
  scores are *reported* here, not relative-gated (they're noisy); their catastrophic floor lives in
  the answer-quality gate below. Exit code 2 on regression.
- **Regression gate** (label-free, cheap): did a query's retrieved seed **source-title** set *drift*
  from the baseline (Jaccard)? Catches unintended reshuffles with no labels and no LLM. Keys on
  **source titles (corpus filenames), not per-ingest Source UUIDs** — so it's stable across
  re-ingests (a re-ingest with equivalent retrieval scores Jaccard ≈ 1.0, not 0.0). New/absent queries
  are skipped (not failed). A baseline that **predates stable-title identity** (rows without `seed_source_titles`) can't
  be compared on stable identity, so the gate **fails loudly with an actionable "re-save the baseline
  with --save-baseline" message** rather than silently passing or spuriously failing — re-save it
  to re-enable drift gating.

## Cost & latency budget

The harness meters **token usage per document (ingest) and per query** and gates on **absolute
token/call ceilings** (not %-of-baseline). Budget is expressed in **tokens, not dollars** — dollars
move with provider pricing; tokens are the stable primitive. A derived `$` estimate is printed for
humans (from a price map: Bedrock Opus 4.8 $5/$25 per 1M, Titan v2 $0.02/1M) but is never the gate.

| Gate (absolute ceiling) | Value | Why |
|---|---|---|
| per-query LLM calls | ≤ 6 | single-step PPR + one synth must not become iterative agentic hops |
| per-query output tokens | ≤ 3000 | output tokens dominate latency + cost |
| per-document ingest tokens | ≤ 80,000 | catches a runaway (e.g. reconciliation re-reading the doc per entity) |

These are **generous first-cut ceilings** (the first real-Bedrock gate run tightens the ingest
ceiling to its observed median). They run inside `stoa eval run --baseline` alongside the
correctness + regression gates; exit code 2 if any gate fails. **Wall-clock latency is metered and
reported, but NOT gated** — it's too noisy (network/region/load; public benchmarks use a multi-day
median). The gate uses the deterministic proxy (LLM-call count + output-token count), which are the
mechanical drivers of latency. *(A soft "warn" tier below each ceiling was considered but
deliberately not built — the verdict only needs the hard FAIL line; a single ceiling keeps the
gate simple.)*

## Answer quality

Beyond faithfulness + answer-coverage, the judge also scores **answer-relevancy** — it
reverse-generates questions from the answer and measures their embedding similarity to the original
question, catching evasive / padded / off-intent answers that faithfulness and coverage both miss
(it's reference-free, so it needs no gold answer). It is **reported, not hard-gated** this cycle
(LLM-judge scores are noisy run-to-run).

Faithfulness + coverage use a **two-tier gate**: their fine-grained values are **reported** (a
0.96→0.94 wobble is judge noise, not a regression), but a drop **below a catastrophic floor (0.80)
FAILS** — a hallucination/omission spike is real breakage. (`judge_floor_gate`, run inside `stoa eval
run --baseline`.) So judge metrics never block on noise, yet a genuine collapse still trips the gate.
The deterministic recall / citation / decline metrics (and the per-slice recall floors) remain the
**hard** gates — exact arithmetic is gate-able; a graded verdict is two-tiered (floor-gated, finely
reported).

## Comparing configs (the point)

`stoa eval compare` runs the **same** queries through two configs and reports a **paired McNemar**
diff (*"B fixed 4 queries A failed, broke 0 → significant"*). Pairing is why ~10–40 queries can
detect a real win where an unpaired before/after couldn't. Always compare on the **same frozen
corpus**.

> **Non-determinism caveat:** graph extraction is LLM-driven, so re-ingesting the same corpus with a
> real provider can shift nodes/claims slightly run-to-run. The correctness gate (recall/Hit@1 with
> tolerance) is the trustworthy real-provider gate. The label-free regression gate keys on **stable
> source titles**, so its seed-title sets *are* now comparable across separate re-ingests
> (the UUID instability that previously made it re-ingest-fragile is gone) — though within a single
> `compare` run (same ingested brain, two retrieval configs) it remains the most precise.

## The `bench` benchmark — headroom to measure a win

`corpus/` and `corpus_multihop/` are **seed-saturated**: with so few docs a plain-vector search already
retrieves nearly all the gold, so the graph/PPR/reranker have no headroom to *show* a benefit. `stoa eval
bench` fixes this with a
**distractor-rich, bucketed, honest** benchmark (library: `backend/stoa/eval/bench/`). It is **additive** —
it touches no engine code, reuses `retrieve`/`synthesize`/`ingest_corpus` as a client — and its corpus is
**programmatically generated + license-clean** (safe to publish).

```bash
cd backend
# 1) generate the deterministic corpus + queries (no DB/provider needed)
uv run stoa eval bench --gen --size medium            # small | mid | medium | large

# 2) run it end-to-end (real Bedrock; a FRESH migrated pg is recommended, not the shared dev db).
#    Current Claude models need an inference-profile id (us.anthropic.* / global.anthropic.*), NOT the
#    raw foundation-model id. The answerer is held identical across all arms, so it never biases the compare.
export STOA_LLM_PROVIDER=bedrock STOA_AWS_REGION=us-west-2 AWS_PROFILE=default
export STOA_MODEL_CHAT=bedrock/us.anthropic.claude-haiku-4-5-20251001-v1:0
export STOA_MODEL_DESCRIBE=$STOA_MODEL_CHAT STOA_MODEL_EXTRACT=$STOA_MODEL_CHAT STOA_MODEL_RECONCILE=$STOA_MODEL_CHAT
uv run stoa eval bench --corpus eval/bench_corpus --queries eval/queries_bench.yaml --save bench.json
# optional: grade open-ended faithfulness with a DIFFERENT-family judge (defeats self-preference bias)
#   --judge-model bedrock/amazon.nova-premier-v1:0     (core metrics are judge-free by default)
```

**What it does differently:**
- **Three arms, single-ingest:** `closed_book` (no retrieval — measures what the model already knew),
  `naive` (plain-vector single-shot: hybrid/ppr/gate/seed-vector off, depth 0), and `stoa` (full engine).
  The corpus is ingested **once** (the arms differ only in retrieval-time knobs).
- **Six difficulty buckets** (by query-id prefix): `mh-` multi-hop, `alias-` entity-resolution, `temp-`
  temporal/supersession, `hn-` hard-negative, `noans-` unanswerable, `ctrl-` single-hop control.
- **Honesty gate:** any hard-bucket (`mh/alias/temp/hn`) question the **naive** baseline already *solves*
  (all gold retrieved **and** answered) is **excluded** from the headline and its pass-rate reported — so
  the benchmark can't flatter stoa with questions a dumb baseline aces. `noans/ctrl` are never gated.
- **Objective, judge-free scoring** (answer-point token-F1, All-Recall@k, passage-recall, nDCG/MRR,
  citation precision/coverage, and a CRAG-style +1/0/−1 hallucination-penalized score), reported
  **per-bucket** with **clustered 95% CIs** (cluster by source doc) + a paired **stoa-vs-naive McNemar**.
- **Sizes:** bigger `--size` = more distractors (more headroom) but longer ingest; the `small`/`mid`
  sizes complete fastest (mind background-job time limits).

**Resumable/durable runner for big corpora** (`stoa/eval/bench/batch_run.py`). The one-shot `stoa eval
bench` runs the whole benchmark in ONE transaction — a mid-run kill or sustained Bedrock throttling on a
100+ doc corpus loses ALL ingest. The batch runner splits it into three RESUMABLE phases that commit
incrementally + checkpoint to disk (phase 1 durable paced per-doc ingest into one persistent brain; phase 2
per-(query, arm) scoring appended to a JSONL, skip already-scored; phase 3 pure gated+ungated report). Same
scoring/gate/report seams as `run_bench`, so the numbers are directly comparable. Additive; zero engine
edits. Drive it via `batch_run.main([...])` (or `python -m stoa.eval.bench.batch_run`), ideally as a
background job for large corpora so a long ingest isn't subject to a wall-clock cap. State lives
under a gitignored `--state-dir`.
