"""Tests for the LongMemEval memory-benchmark module (``stoa.eval.bench.longmemeval``).

Two tiers, mirroring test_bench_dataset_run.py / test_bench_batch_run.py:

* PURE — ``_session_doc`` (date inlined + turns rendered), ``_session_slug`` (stable +
  question-namespaced), ``prepare_longmemeval`` (deterministic stratified sample → per-question
  corpora + gold slugs + abstention flag + manifest round-trip), ``_lme_eval_query`` (no_answer for
  ``_abs`` + date inlined for temporal/knowledge-update), and ``report_longmemeval`` /
  ``render_longmemeval`` over synthetic DatasetRows whose ``.dataset`` carries the question_type
  (group-by-type + per-arm CIs + abstention accuracy + render). No DB, no LLM.
* DB-backed (FakeLLM + testcontainers pg17, local ``factory`` sessionmaker fixture like
  test_bench_dataset_run): the 3-question offline fixture is prepared, then ``run_longmemeval`` runs
  END-TO-END — per-question ingest into its OWN brain + 4-arm scoring — and every (question, arm)
  produces a row of the expected shape; the report renders. FakeLLM can't measure quality → SHAPE only.
"""
import json
import math
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

import stoa.eval.bench.dataset_run as dr
import stoa.eval.bench.longmemeval as lme
from stoa.config import Settings
from stoa.models import Base
from stoa.providers.llm import FakeLLM

_FIX = Path(__file__).parent / "fixtures" / "bench_datasets" / "longmemeval_sample.json"


# -- local fixtures / helpers ------------------------------------------------------------------------
@pytest.fixture()
def factory(pg_url):
    """A sessionmaker over a freshly-migrated pgvector DB — mirrors test_bench_dataset_run's
    ``factory`` (run_longmemeval opens its OWN per-unit ``session_scope`` from it)."""
    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    f = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    yield f
    engine.dispose()


def _noop_sleep(_seconds):
    return None


def _generic_extraction_json():
    """A generic always-valid extraction payload, reused for EVERY FakeLLM call (cycled)."""
    return json.dumps({
        "entities": [{"name": "Company", "type": "org", "summary": "A generic company"}],
        "relationships": [],
        "claims": [{"entity": "Company", "text": "A company exists"}],
    })


def _fake_llm():
    return FakeLLM(responses=[_generic_extraction_json()])


# =====================================================================================================
# PURE: _session_doc
# =====================================================================================================
def test_session_doc_inlines_date_and_renders_turns():
    doc = lme._session_doc("2023/03/01 (Wed) 09:00",
                           [{"role": "user", "content": "hello there"},
                            {"role": "assistant", "content": "hi back"}])
    # the date is INLINED in a header (stoa has no native doc-date field → must be in the text)
    assert "2023/03/01 (Wed) 09:00" in doc
    assert doc.startswith("# Conversation on 2023/03/01 (Wed) 09:00")
    # each turn rendered as **role:** content
    assert "**user:** hello there" in doc
    assert "**assistant:** hi back" in doc


def test_session_doc_tolerates_has_answer_and_extra_keys():
    doc = lme._session_doc("2023/01/01 (Sun) 00:00",
                           [{"role": "user", "content": "q", "has_answer": True}])
    assert "**user:** q" in doc
    assert "2023/01/01 (Sun) 00:00" in doc


# =====================================================================================================
# PURE: _session_slug
# =====================================================================================================
def test_session_slug_stable_and_namespaced():
    s1 = lme._session_slug("temp001", "sess_a1")
    s2 = lme._session_slug("temp001", "sess_a1")
    assert s1 == s2                          # stable / deterministic
    assert s1.endswith(".md")
    # namespaced by question_id: same session id under a DIFFERENT question → different slug
    other = lme._session_slug("know002", "sess_a1")
    assert other != s1
    # different session id under the same question → different slug
    assert lme._session_slug("temp001", "sess_a2") != s1


# =====================================================================================================
# PURE: prepare_longmemeval (stratified by weights) + manifest round-trip
# =====================================================================================================
def test_prepare_longmemeval_weights_corpora_gold_and_abstention(tmp_path):
    out = tmp_path / "lme"
    qs = lme.prepare_longmemeval(
        src_json=str(_FIX), n=3, seed=1, out_root=str(out),
        weights={"temporal-reasoning": 1, "knowledge-update": 1, "abstention": 1})
    assert len(qs) == 3
    by_id = {q.question_id: q for q in qs}
    assert set(by_id) == {"temp001", "know002", "miss003_abs"}
    assert {q.question_type for q in qs} == {"temporal-reasoning", "knowledge-update",
                                             "single-session-user"}

    # per-question corpora written (one .md doc per haystack session, date inlined)
    temp = by_id["temp001"]
    corpus = Path(temp.corpus_dir)
    docs = sorted(p.name for p in corpus.glob("*.md"))
    assert len(docs) == 2                     # two haystack sessions
    body = (corpus / lme._session_slug("temp001", "sess_a1")).read_text()
    assert "2023/03/01 (Wed) 09:00" in body and "Acme" in body

    # gold = the slugs of answer_session_ids (present in the haystack)
    assert temp.gold_session_slugs == [lme._session_slug("temp001", "sess_a1")]
    assert by_id["know002"].gold_session_slugs == [lme._session_slug("know002", "sess_b2")]
    assert temp.is_abstention is False

    # abstention item: flagged + NO gold (its answer session is not in the haystack)
    ab = by_id["miss003_abs"]
    assert ab.is_abstention is True
    assert ab.gold_session_slugs == []
    assert Path(ab.corpus_dir).is_dir() and len(list(Path(ab.corpus_dir).glob("*.md"))) == 2

    # manifest persisted + round-trips through LMEQuestion.from_dict
    manifest = json.loads((out / "manifest.json").read_text())
    round = [lme.LMEQuestion.from_dict(d) for d in manifest["questions"]]
    assert {q.question_id for q in round} == set(by_id)
    r_temp = next(q for q in round if q.question_id == "temp001")
    assert r_temp.to_dict() == temp.to_dict()


def test_prepare_longmemeval_proportional_returns_all_when_n_ge_total(tmp_path):
    """weights=None → proportional across question_type; n >= total returns every question."""
    out = tmp_path / "lme_prop"
    qs = lme.prepare_longmemeval(src_json=str(_FIX), n=10, seed=3, out_root=str(out))
    assert {q.question_id for q in qs} == {"temp001", "know002", "miss003_abs"}


def test_prepare_longmemeval_is_deterministic(tmp_path):
    w = {"temporal-reasoning": 1, "knowledge-update": 1, "abstention": 1}
    a = lme.prepare_longmemeval(src_json=str(_FIX), n=3, seed=5, out_root=str(tmp_path / "a"), weights=w)
    b = lme.prepare_longmemeval(src_json=str(_FIX), n=3, seed=5, out_root=str(tmp_path / "b"), weights=w)
    assert [q.question_id for q in a] == [q.question_id for q in b]


# =====================================================================================================
# PURE: _lme_eval_query
# =====================================================================================================
def test_lme_eval_query_abstention_sets_no_answer_and_empty_gold():
    q = lme.LMEQuestion(question_id="miss003_abs", question_type="single-session-user",
                        question="What is my sister's phone number?",
                        answer="should decline", question_date="2023/06/12 (Mon) 09:30",
                        is_abstention=True, gold_session_slugs=[], corpus_dir="x")
    eq = lme._lme_eval_query(q)
    assert eq.id == "miss003_abs"
    assert eq.no_answer_expected is True
    assert eq.answer == ""                      # abstention → gold answer blanked
    assert eq.relevant_source_ids == []
    assert eq.content_type == "conversation"


def test_lme_eval_query_temporal_inlines_the_date():
    q = lme.LMEQuestion(question_id="temp001", question_type="temporal-reasoning",
                        question="How long ago did I start my job?",
                        answer="three months", question_date="2023/06/01 (Thu) 10:00",
                        is_abstention=False, gold_session_slugs=["g.md"], corpus_dir="x")
    eq = lme._lme_eval_query(q)
    assert "2023/06/01 (Thu) 10:00" in eq.question          # date prefixed
    assert "How long ago did I start my job?" in eq.question
    assert eq.answer == "three months"
    assert eq.relevant_source_ids == ["g.md"]


def test_lme_eval_query_knowledge_update_inlines_date_and_multisession_flag():
    q = lme.LMEQuestion(question_id="know002", question_type="knowledge-update",
                        question="What car do I drive?", answer="Tesla",
                        question_date="2023/06/10 (Sat) 12:00", is_abstention=False,
                        gold_session_slugs=["g.md"], corpus_dir="x")
    eq = lme._lme_eval_query(q)
    assert "2023/06/10 (Sat) 12:00" in eq.question
    assert eq.multi_hop is False

    ms = lme.LMEQuestion(question_id="ms1", question_type="multi-session", question="Q?",
                         answer="A", question_date="2023/06/10 (Sat) 12:00", is_abstention=False,
                         gold_session_slugs=[], corpus_dir="x")
    assert lme._lme_eval_query(ms).multi_hop is True


# =====================================================================================================
# PURE: report_longmemeval + render_longmemeval over synthetic DatasetRows
# =====================================================================================================
# per-type arm profiles (closed_book leaves retrieval metrics NaN by omission)
_ARM_PROFILE = {
    "closed_book": dict(answer_em=0.0, answer_f1=0.2, truthfulness=-1.0,
                        llm_calls=1.0, output_tokens=30.0, wall_ms=50.0),
    "naive": dict(recall_at_5=0.5, cited_recall_at_5=0.3, answer_em=0.0, answer_f1=0.4,
                  truthfulness=-1.0, llm_calls=1.0, retrieval_calls=1.0, output_tokens=40.0,
                  wall_ms=100.0),
    "stoa": dict(recall_at_5=0.9, cited_recall_at_5=0.8, answer_em=1.0, answer_f1=0.9,
                 truthfulness=1.0, llm_calls=1.0, retrieval_calls=1.0, output_tokens=45.0,
                 wall_ms=120.0),
    "iterative": dict(recall_at_5=0.7, cited_recall_at_5=0.6, answer_em=1.0, answer_f1=0.7,
                      truthfulness=1.0, llm_calls=6.0, retrieval_calls=3.0, output_tokens=200.0,
                      wall_ms=800.0),
}


def _write_synthetic_rows(out_root):
    """Two temporal + one knowledge-update answerable questions, plus one abstention question whose
    correct behavior is to decline (truthfulness 0 == correct abstention). ``.dataset`` carries the
    question_type category. Each answerable question gets a distinct primary_gold_source."""
    jsonl = str(Path(out_root) / "rows.jsonl")
    answerable = [("temp-1", "temporal-reasoning", "a.md"),
                  ("temp-2", "temporal-reasoning", "b.md"),
                  ("know-1", "knowledge-update", "c.md")]
    for qid, qtype, gold in answerable:
        for arm, prof in _ARM_PROFILE.items():
            dr.append_row(jsonl, dr.DatasetRow(dataset=qtype, query_id=qid, arm=arm, bucket="other",
                                               primary_gold_source=gold, declined=False, **prof))
    # abstention question: naive/closed answer wrongly (truthfulness -1), stoa/iterative decline (0)
    for arm in ("closed_book", "naive"):
        dr.append_row(jsonl, dr.DatasetRow(dataset="single-session-user", query_id="ab-1_abs",
                                           arm=arm, bucket="other", primary_gold_source="ab-1_abs",
                                           truthfulness=-1.0, declined=False, answer_em=0.0,
                                           answer_f1=0.0, llm_calls=1.0, wall_ms=10.0))
    for arm in ("stoa", "iterative"):
        dr.append_row(jsonl, dr.DatasetRow(dataset="single-session-user", query_id="ab-1_abs",
                                           arm=arm, bucket="other", primary_gold_source="ab-1_abs",
                                           truthfulness=0.0, declined=True, answer_em=0.0,
                                           answer_f1=0.0, llm_calls=1.0, wall_ms=10.0))


def _synthetic_questions():
    def mk(qid, qtype, is_abs):
        return lme.LMEQuestion(question_id=qid, question_type=qtype, question="q", answer="a",
                               question_date="2023/06/01 (Thu) 10:00", is_abstention=is_abs,
                               gold_session_slugs=[], corpus_dir="x")
    return [mk("temp-1", "temporal-reasoning", False), mk("temp-2", "temporal-reasoning", False),
            mk("know-1", "knowledge-update", False), mk("ab-1_abs", "single-session-user", True)]


def test_report_longmemeval_groups_by_type_and_scores_arms(tmp_path):
    _write_synthetic_rows(tmp_path)
    result = lme.report_longmemeval(out_root=str(tmp_path), questions=_synthetic_questions())

    assert result["n_rows"] == 3 * 4 + 4            # 3 answerable x 4 arms + 1 abstention x 4 arms
    # grouped by question_type (the .dataset field)
    assert set(result["by_type"]) == {"temporal-reasoning", "knowledge-update", "single-session-user"}

    # per group per arm: mean_ci for the LME metric family
    tr = result["by_type"]["temporal-reasoning"]["arms"]
    for arm in ("closed_book", "naive", "stoa", "iterative"):
        m = tr[arm]["metrics"]
        for metric in ("answer_em", "answer_f1", "truthfulness", "recall_at_5", "cited_recall_at_5"):
            assert {"mean", "lo", "hi", "n"} <= set(m[metric]), (arm, metric)
    assert abs(tr["stoa"]["metrics"]["answer_f1"]["mean"] - 0.9) < 1e-9
    assert abs(tr["naive"]["metrics"]["answer_f1"]["mean"] - 0.4) < 1e-9

    # overall block present, aggregates every arm
    ov = result["overall"]["arms"]
    assert set(ov) == {"closed_book", "naive", "stoa", "iterative"}

    # paired stoa-vs-naive on em/f1/truthfulness with holm across the family (overall)
    paired = result["overall"]["paired"]
    for metric in ("answer_em", "answer_f1", "truthfulness"):
        p = paired[metric]
        assert {"mean_diff", "lo", "hi", "p_value", "holm_p"} <= set(p), metric
        assert p["mean_diff"] > 0.0                 # stoa beats naive
    # McNemar on EM-correct overall (stoa em=1 on the 3 answerable, naive em=0 → 3 fixed)
    assert result["overall"]["mcnemar"]["b_fixed"] == 3

    # abstention accuracy reported SEPARATELY: 1 abstention question; stoa/iterative declined (correct),
    # closed_book/naive did not (wrong).
    ab = result["abstention"]
    assert ab["n_questions"] == 1
    assert abs(ab["by_arm"]["stoa"]["accuracy"] - 1.0) < 1e-9
    assert abs(ab["by_arm"]["naive"]["accuracy"] - 0.0) < 1e-9
    assert 0.0 <= ab["by_arm"]["closed_book"]["accuracy"] <= 1.0

    # JSON-safe (NaN -> null)
    json.dumps(result, allow_nan=False)


def test_render_longmemeval_has_types_abstention_cost_and_truthfulness(tmp_path):
    _write_synthetic_rows(tmp_path)
    out = lme.render_longmemeval(
        lme.report_longmemeval(out_root=str(tmp_path), questions=_synthetic_questions()))
    assert "LongMemEval" in out
    # rows = question types
    assert "temporal-reasoning" in out and "knowledge-update" in out
    # answer_f1 cells + a truthfulness line
    assert "truthfulness" in out
    # abstention block + cost block
    assert "Abstention" in out
    assert "Cost" in out
    # arms appear as columns
    assert "stoa" in out and "naive" in out


# =====================================================================================================
# DB-backed: prepare (offline) -> run_longmemeval (per-question ingest + 4-arm score) -> report render
# =====================================================================================================
def test_run_longmemeval_end_to_end_per_question(factory, tmp_path):
    """The 3-question offline fixture is prepared, then run END-TO-END: each question's haystack is
    ingested into its OWN brain and all four arms are scored against it. Every (question, arm) produces
    a row of the expected shape; abstention row has empty gold → NaN recall; report renders. SHAPE only.
    Also proves resume: a second pass adds no duplicate (question, arm)."""
    out = tmp_path / "lme"
    qs = lme.prepare_longmemeval(
        src_json=str(_FIX), n=3, seed=1, out_root=str(out),
        weights={"temporal-reasoning": 1, "knowledge-update": 1, "abstention": 1})
    assert len(qs) == 3

    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    lme.run_longmemeval(factory=factory, settings=settings, llm=_fake_llm(), questions=qs,
                        out_root=str(out), _sleep=_noop_sleep)

    jsonl = str(out / "rows.jsonl")
    by_arm = dr.load_rows_by_arm(jsonl)
    for arm in ("closed_book", "naive", "stoa", "iterative"):
        assert len(by_arm[arm]) == 3           # one row per question
        assert all(not r.error for r in by_arm[arm]), [r.error for r in by_arm[arm] if r.error]
        # the question_type CATEGORY is carried on DatasetRow.dataset
        assert {r.dataset for r in by_arm[arm]} == {"temporal-reasoning", "knowledge-update",
                                                    "single-session-user"}

    # per-question ingest → per-question checkpoint + its own brain
    cp = out / "temp001" / "ingest_checkpoint.json"
    assert cp.exists()
    ck = json.loads(cp.read_text())
    assert ck["brain_id"] and ck["brain_name"] == "lme-temp001"
    know_brain = json.loads((out / "know002" / "ingest_checkpoint.json").read_text())["brain_id"]
    assert know_brain != ck["brain_id"]        # ONE brain PER QUESTION (not a shared pool)

    # closed_book has NaN retrieval metrics but finite cost; answerable retrieval arms carry finite recall
    for r in by_arm["closed_book"]:
        assert math.isnan(r.recall_at_5) and math.isnan(r.retrieval_calls)
        assert not math.isnan(r.llm_calls) and not math.isnan(r.output_tokens)
    for arm in ("naive", "stoa", "iterative"):
        for r in by_arm[arm]:
            if r.query_id == "miss003_abs":
                assert math.isnan(r.recall_at_5)     # abstention → empty gold → undefined recall
            else:
                assert not math.isnan(r.recall_at_5), (arm, r.query_id)
            assert not math.isnan(r.truthfulness)

    # resume: a second invocation skips every already-scored (question, arm) — no duplicates.
    before = dr.scored_pairs(jsonl)
    lme.run_longmemeval(factory=factory, settings=settings, llm=_fake_llm(), questions=qs,
                        out_root=str(out), _sleep=_noop_sleep)
    assert dr.scored_pairs(jsonl) == before
    assert len(dr.load_rows(jsonl)) == 3 * 4

    # report renders + is JSON-safe
    result = lme.report_longmemeval(out_root=str(out), questions=qs)
    rendered = lme.render_longmemeval(result)
    assert "LongMemEval" in rendered
    json.dumps(result, allow_nan=False)
    assert result["abstention"]["n_questions"] == 1


def test_run_longmemeval_respects_max_questions(factory, tmp_path):
    """max_questions bounds the questions PROCESSED this invocation (resumable slicing)."""
    out = tmp_path / "lme"
    qs = lme.prepare_longmemeval(
        src_json=str(_FIX), n=3, seed=1, out_root=str(out),
        weights={"temporal-reasoning": 1, "knowledge-update": 1, "abstention": 1})
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    lme.run_longmemeval(factory=factory, settings=settings, llm=_fake_llm(), questions=qs,
                        out_root=str(out), max_questions=1, _sleep=_noop_sleep)
    # exactly one question scored (4 arms)
    assert len(dr.load_rows(str(out / "rows.jsonl"))) == 4
