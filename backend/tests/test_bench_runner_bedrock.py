"""RUN_EVAL-gated real-Bedrock smoke for the honest-benchmark runner.

The deterministic FakeLLM tier (test_bench_runner.py) proves the WIRING but cannot measure real
retrieval/answer quality. This tier runs run_bench once against a REAL provider over a tiny
throwaway corpus and asserts only that the run COMPLETES with a real report + gate + rows (all three
arms, real metrics) — a minimal end-to-end liveness check, not a quality bar (the full-corpus quality
run lives elsewhere). Skipped unless RUN_EVAL=1 (require_eval fixture); e.g.:

    RUN_EVAL=1 STOA_LLM_PROVIDER=bedrock AWS_REGION=us-west-2 \
    uv run pytest tests/test_bench_runner_bedrock.py -q -s
"""
from __future__ import annotations

import math
import os
import tempfile

from stoa.config import Settings
from stoa.eval.fixtures import EvalQuery, EvalSet


def _settings(**over) -> Settings:
    base = dict(
        _env_file=None,
        llm_provider=os.environ.get("STOA_LLM_PROVIDER", "bedrock"),
        aws_region=os.environ.get("AWS_REGION", "us-west-2"),
        model_structured_mode="function",
        contextual_retrieval=False,
    )
    base.update(over)
    return Settings(**base)


def _llm():
    from stoa.providers.llm import get_llm
    return get_llm(_settings())


def _eval_set() -> EvalSet:
    """A minimal answerable + unanswerable + control set over a 2-doc corpus."""
    return EvalSet(seed_k=8, queries=[
        EvalQuery(id="mh-1", question="Where is Acme based and what does it build?",
                  content_type="narrative", relevant_source_ids=["acme.md"],
                  expected_answer_points=["Seattle", "widgets"], multi_hop=True, must_cite=True),
        EvalQuery(id="noans-1", question="What is Acme's exact annual revenue in 2019?",
                  content_type="narrative", relevant_source_ids=[], no_answer_expected=True,
                  must_cite=False),
        EvalQuery(id="ctrl-1", question="In which city does Globex operate?",
                  content_type="narrative", relevant_source_ids=["globex.md"],
                  expected_answer_points=["Tokyo"], must_cite=True),
    ])


def test_run_bench_bedrock_smoke(require_eval, db_session):
    """run_bench completes end-to-end on a REAL provider and produces a populated report + gate."""
    from stoa.eval.bench.runner import run_bench, BenchRunResult
    from stoa.eval.bench.report import to_json

    with tempfile.TemporaryDirectory() as store, tempfile.TemporaryDirectory() as corpus:
        with open(os.path.join(corpus, "acme.md"), "w") as fh:
            fh.write("Acme Corp is headquartered in Seattle. Acme builds widgets for industry.")
        with open(os.path.join(corpus, "globex.md"), "w") as fh:
            fh.write("Globex operates out of Tokyo and manufactures precision gadgets.")

        settings = _settings(storage_fs_root=store)
        result = run_bench(session=db_session, settings=settings, llm=_llm(),
                           eval_set=_eval_set(), corpus_dir=corpus)

    assert isinstance(result, BenchRunResult)
    j = to_json(result.report)
    assert set(j["arms"]) == {"closed_book", "naive", "stoa"}

    # every (query, arm) scored (3 arms × 3 queries), and the run wasn't a wall of errors.
    for arm in ("closed_book", "naive", "stoa"):
        assert len(result.rows_by_arm[arm]) == 3
    errored = [r for arm in result.rows_by_arm.values() for r in arm if r.error]
    assert not errored, [r.error for r in errored]

    # real retrieval metrics on the answerable multi-hop query (finite, in-range) on the stoa arm.
    stoa_mh = next(r for r in result.rows_by_arm["stoa"] if r.query_id == "mh-1")
    assert not math.isnan(stoa_mh.all_recall) and 0.0 <= stoa_mh.all_recall <= 1.0
    # closed_book has no retrieval → NaN retrieval metrics.
    cb_mh = next(r for r in result.rows_by_arm["closed_book"] if r.query_id == "mh-1")
    assert math.isnan(cb_mh.all_recall)

    # gate populated over the naive arm: every query is decided exactly once, and the always-kept
    # buckets (unanswerable / control) survive regardless of naive performance (mh-1 may be gated out).
    assert set(result.gate.kept_ids) | set(result.gate.excluded_ids) == {"mh-1", "noans-1", "ctrl-1"}
    assert {"noans-1", "ctrl-1"} <= set(result.gate.kept_ids)
