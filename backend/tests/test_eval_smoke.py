import math

import pytest

from stoa.config import Settings
from stoa.db import make_session_factory, session_scope
from stoa.eval.fixtures import load_eval_set
from stoa.eval.run import run_eval
from stoa.providers.llm import get_llm

pytestmark = pytest.mark.eval


def test_eval_smoke_real_provider(require_eval):
    """Deterministic guardrails on a small real-provider run: prove the harness drives the real
    ingest -> retrieve -> answer loop end to end. The fake LLM hash-embeds (masking retrieval
    quality), so this MUST run against a real provider — gated by RUN_EVAL=1 + a real
    STOA_LLM_PROVIDER + a reachable DB. Asserts (a) at least one answerable query retrieved its
    gold source into the assembled context, and (b) must_cite holds for answerable queries."""
    settings = Settings()
    eval_set = load_eval_set("eval/queries.yaml")
    # smoke = first 4 queries to keep it cheap (one real ingest + 4 retrieve/answer cycles)
    eval_set.queries = eval_set.queries[:4]
    factory = make_session_factory(settings)
    llm = get_llm(settings)
    with session_scope(factory) as s:
        report = run_eval(session=s, settings=settings, llm=llm, judge=None,
                          eval_set=eval_set, corpus_dir="eval/corpus", config_label="smoke")

    # at least one answerable query retrieved its gold source into the assembled context
    answerable = [r for r in report.rows if not math.isnan(r.context_recall)]
    assert answerable, "no answerable rows produced"
    assert any(r.context_recall > 0 for r in answerable), "no gold source reached context"
    # must_cite holds for answerable (non-no_answer) queries
    assert all(r.cited for r in report.rows if r.must_cite_applies), \
        "an answerable query produced no citation"
    # no query crashed (per-query failure isolation would have set .error)
    assert all(r.error is None for r in report.rows), \
        f"a query errored: {[(r.query_id, r.error) for r in report.rows if r.error]}"


def test_single_ingest_compare_uses_one_ingest(require_eval, monkeypatch):
    """Real-provider: a single-ingest compare scores two arms from ONE ingest (the 2x win +
    de-confound). Asserts ingest_corpus is called exactly once across both arms."""
    import stoa.eval.corpus as corpus_mod
    import stoa.eval.run as run_mod
    from stoa.eval.corpus import teardown_brain
    from stoa.eval.run import score_arm

    settings = Settings()
    eval_set = load_eval_set("eval/queries.yaml")
    eval_set.queries = eval_set.queries[:3]  # keep it cheap
    factory = make_session_factory(settings)
    llm = get_llm(settings)
    judge = None

    # Spy the SAME real ingest at BOTH bind sites — the name imported into stoa.eval.run AND the
    # name on stoa.eval.corpus (the one the test calls below) — so the count is honest regardless
    # of which site fires. score_arm performs NO ingest, so the single explicit ingest below is the
    # only call: calls["n"] == 1 proves scoring two arms reuses one ingested brain.
    calls = {"n": 0}
    real_ingest = corpus_mod.ingest_corpus

    def _spy(**kw):
        calls["n"] += 1
        return real_ingest(**kw)
    monkeypatch.setattr(corpus_mod, "ingest_corpus", _spy)
    monkeypatch.setattr(run_mod, "ingest_corpus", _spy)

    with session_scope(factory) as s:
        corpus = corpus_mod.ingest_corpus(session=s, settings=settings, llm=llm,
                                          corpus_dir="eval/corpus")
        s.flush()
        rep_off = score_arm(session=s, settings=settings, llm=llm, judge=judge,
                            eval_set=eval_set, corpus=corpus, config_label="off",
                            reranker_override="off")
        rep_on = score_arm(session=s, settings=settings, llm=llm, judge=judge,
                           eval_set=eval_set, corpus=corpus, config_label="off2",
                           reranker_override="off")
        teardown_brain(s, corpus.brain_id)
        s.flush()

    assert calls["n"] == 1                       # ONE ingest, two arms
    assert len(rep_off.rows) == 3 and len(rep_on.rows) == 3
    assert all(r.error is None for r in rep_off.rows + rep_on.rows)
