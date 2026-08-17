"""RUN_EVAL A/B (red-team fix 4): the structured-output SHAPE change is INGEST-touching (it
alters EXTRACT/DESCRIBE output), so a valid comparison RE-INGESTS the corpus under each shape on the
SAME model, everything else held fixed, then scores the same query set. This is the eval-validity
rule ("hold fixed what the feature doesn't change, rebuild what it might").

Two arms on ONE real model:
  * arm "function"     — force the legacy forced-tool path (today's default shape).
  * arm "json_schema"  — force the new strict response_format path (the new shape).

This A/B is an OPTIONAL follow-up, not a gate. The OpenAI EXTRACT/RECONCILE/CHAT default was promoted
gpt-5.5 → gpt-5.6-sol via a live-works verification (a real gpt-5.6-sol structured
extract via strict json_schema passed once request-shaping unlocked the family) — NOT via this
RUN_EVAL quality/cost comparison. This harness stays available to run that quality/cost A/B if wanted.
It is gated behind RUN_EVAL=1 + a real provider + a reachable DB, and is re-runnable. Use a haiku-class
model (fast/cheap) for the OpenAI/Bedrock defaults per the program's live-invoke policy. Knobs (env):
STOA_EVAL_AB_DOCS / STOA_EVAL_AB_QUERIES cap the corpus/query subset to bound time (defaults keep it small).
"""
from __future__ import annotations

import math
import os

import pytest

pytestmark = pytest.mark.eval


def _subset(seq, cap_env, default):
    cap = int(os.environ.get(cap_env, default))
    return seq[:cap] if cap > 0 else seq


def _score_arm_with_mode(*, mode, settings, llm, eval_set, corpus_dir, session_scope, factory):
    """Ingest the corpus + score every query with the structured mode forced to `mode`. Returns the
    RunReport. A fresh ingest per arm (the shape changes the extracted graph)."""
    from dataclasses import replace as dc_replace

    from stoa.eval.corpus import ingest_corpus, teardown_brain
    from stoa.eval.run import score_arm
    from stoa.providers.models import resolve_model_config

    # Force the shape by stamping the override onto the resolved ModelConfig the provider carries.
    forced_cfg = dc_replace(resolve_model_config(settings), structured_mode_override=mode)
    from stoa.providers.llm import LiteLLMProvider
    forced_llm = LiteLLMProvider(forced_cfg)

    with session_scope(factory) as s:
        corpus = ingest_corpus(session=s, settings=settings, llm=forced_llm,
                               corpus_dir=corpus_dir, brain_name=f"ab-{mode}")
        s.flush()
        report = score_arm(session=s, settings=settings, llm=forced_llm, judge=None,
                           eval_set=eval_set, corpus=corpus, config_label=mode)
        teardown_brain(s, corpus.brain_id)
        s.flush()
    return report


def test_structured_shape_ab_forced_tool_vs_json_schema(require_eval):
    """Re-ingest + re-score under both shapes on the current default model; assert json_schema does
    not REGRESS the primary retrieval guardrail vs forced-tool (context_recall on answerable queries).
    Prints both aggregates so a human reviewer sees the A/B, per the eval-validity rule."""
    from stoa.config import Settings
    from stoa.db import make_session_factory, session_scope
    from stoa.eval.fixtures import load_eval_set

    settings = Settings()
    eval_set = load_eval_set("eval/queries.yaml")
    eval_set.queries = _subset(eval_set.queries, "STOA_EVAL_AB_QUERIES", 6)
    factory = make_session_factory(settings)
    from stoa.providers.llm import get_llm
    _ = get_llm(settings)   # fail fast on a misconfigured provider before the (costly) ingests

    rep_fn = _score_arm_with_mode(mode="function", settings=settings, llm=None, eval_set=eval_set,
                                  corpus_dir="eval/corpus", session_scope=session_scope, factory=factory)
    rep_js = _score_arm_with_mode(mode="json_schema", settings=settings, llm=None, eval_set=eval_set,
                                  corpus_dir="eval/corpus", session_scope=session_scope, factory=factory)

    agg_fn, agg_js = rep_fn.aggregate(), rep_js.aggregate()
    print("\n=== structured-shape A/B (same model, re-ingested per arm) ===")
    for key in ("context_recall@k", "all_recall@k", "seed_recall@k", "must_cite_pass"):
        print(f"  {key:>18}: function={agg_fn.get(key)!r:>10}  json_schema={agg_js.get(key)!r:>10}")

    # No arm crashed.
    assert all(r.error is None for r in rep_fn.rows), \
        [(r.query_id, r.error) for r in rep_fn.rows if r.error]
    assert all(r.error is None for r in rep_js.rows), \
        [(r.query_id, r.error) for r in rep_js.rows if r.error]

    # Primary guardrail: json_schema must not materially regress context_recall vs forced-tool.
    # A small tolerance absorbs LLM nondeterminism on a small subset (the decisive full run is a
    # larger corpus/query set via the env knobs). NaN-safe.
    cr_fn = agg_fn.get("context_recall@k", math.nan)
    cr_js = agg_js.get("context_recall@k", math.nan)
    if not (math.isnan(cr_fn) or math.isnan(cr_js)):
        assert cr_js >= cr_fn - 0.15, f"json_schema regressed context_recall: {cr_js} < {cr_fn} - 0.15"
