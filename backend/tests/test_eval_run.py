import json
import math

import stoa.eval.run as run_mod
from stoa.config import Settings
from stoa.eval.corpus import ingest_corpus
from stoa.eval.judge import JudgeVerdict
from stoa.providers.llm import FakeLLM
from stoa.eval.fixtures import EvalSet, EvalQuery
from stoa.eval.run import run_eval, score_arm, RunReport


def _extraction_json():
    return json.dumps({
        "entities": [{"name": "Acme", "type": "org", "summary": "A Seattle company"}],
        "relationships": [],
        "claims": [{"entity": "Acme", "text": "Acme is based in Seattle"}],
    })


def test_run_eval_produces_report_with_per_query_rows(db_session, tmp_path):
    corpus = tmp_path / "corpus"; corpus.mkdir()
    (corpus / "acme.md").write_text("Acme is based in Seattle. It builds widgets in Seattle.")
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    eval_set = EvalSet(seed_k=8, queries=[
        EvalQuery(id="q1", question="Where is Acme based?", content_type="narrative",
                  relevant_source_ids=["acme.md"], expected_answer_points=["Seattle"],
                  must_cite=True),
    ])
    # FakeLLM (cycling): ingest makes two complete() calls (describe + extract) so both must
    # parse as extraction JSON; the third call is the synthesis (the ask) — the answer string.
    llm = FakeLLM(responses=[_extraction_json(), _extraction_json(),
                             "Acme is based in Seattle [1]."])
    report = run_eval(session=db_session, settings=settings, llm=llm, judge=None,
                      eval_set=eval_set, corpus_dir=str(corpus))

    assert isinstance(report, RunReport)
    assert len(report.rows) == 1
    row = report.rows[0]
    assert row.query_id == "q1"
    assert 0.0 <= row.seed_recall <= 1.0
    assert 0.0 <= row.context_recall <= 1.0
    assert row.cited is True                      # answer carried a [1] citation
    assert "narrative" in report.by_content_type  # per-slice bucket exists


def _two_query_set():
    return EvalSet(seed_k=8, queries=[
        EvalQuery(id="q1", question="Where is Acme based?", content_type="narrative",
                  relevant_source_ids=["acme.md"], expected_answer_points=["Seattle"],
                  must_cite=True),
        EvalQuery(id="q2", question="What does Acme build?", content_type="narrative",
                  relevant_source_ids=["acme.md"], expected_answer_points=["widgets"],
                  must_cite=True),
    ])


def _corpus_dir(tmp_path):
    corpus = tmp_path / "corpus"; corpus.mkdir()
    (corpus / "acme.md").write_text("Acme is based in Seattle. It builds widgets in Seattle.")
    return corpus


def test_run_eval_isolates_per_query_failure(db_session, tmp_path, monkeypatch):
    """One query's exception (e.g. provider 429) must NOT void the whole run: it records an
    all-NaN row with `error` set and the loop continues, scoring the rest normally. The
    ingested corpus must survive (savepoint rolls back only the failed query)."""
    corpus = _corpus_dir(tmp_path)
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    eval_set = _two_query_set()
    # ingest = 2 complete() calls; then synthesis per scored query. Cycling covers any count.
    llm = FakeLLM(responses=[_extraction_json(), _extraction_json(),
                             "Acme is based in Seattle [1]."])

    # Make ONLY the first retrieve() blow up, then let the real one run for the rest.
    real_retrieve = run_mod.retrieve
    calls = {"n": 0}

    def flaky_retrieve(**kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("provider 429 (simulated)")
        return real_retrieve(**kw)

    monkeypatch.setattr(run_mod, "retrieve", flaky_retrieve)

    report = run_eval(session=db_session, settings=settings, llm=llm, judge=None,
                      eval_set=eval_set, corpus_dir=str(corpus))

    # The run COMPLETED and produced a row per query.
    assert len(report.rows) == 2
    failed, ok = report.rows[0], report.rows[1]
    # Failed row: error recorded, metrics all NaN, not cited.
    assert failed.query_id == "q1"
    assert failed.error is not None and "429" in failed.error
    assert math.isnan(failed.seed_recall) and math.isnan(failed.context_recall)
    assert failed.cited is False
    # Second row scored normally (corpus survived the savepoint rollback).
    assert ok.query_id == "q2"
    assert ok.error is None
    assert 0.0 <= ok.seed_recall <= 1.0
    assert ok.cited is True


def test_run_eval_surfaces_skipped_corpus_docs(db_session, tmp_path, monkeypatch):
    """A doc skipped during ingest must travel onto the returned RunReport (no silent skip):
    in CI / --save-baseline / compare workflows the skip is otherwise invisible. We fail ONE
    doc's ingest (like test_eval_corpus does), run run_eval over a real eval set, and assert the
    skipped filename is surfaced on report.skipped_corpus_docs."""
    import stoa.eval.corpus as corpus_mod
    from stoa.ingest.extract import ExtractionError

    corpus = tmp_path / "corpus"; corpus.mkdir()
    (corpus / "acme.md").write_text("Acme is based in Seattle. It builds widgets in Seattle.")
    (corpus / "bad.md").write_text("This document will fail extraction.")
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    eval_set = EvalSet(seed_k=8, queries=[
        EvalQuery(id="q1", question="Where is Acme based?", content_type="narrative",
                  relevant_source_ids=["acme.md"], expected_answer_points=["Seattle"],
                  must_cite=True),
    ])

    # Fail ONLY bad.md's ingest; the good doc + synthesis use the cycling FakeLLM.
    real_ingest = corpus_mod.ingest

    def _ingest_or_fail(*args, **kwargs):
        if kwargs.get("filename") == "bad.md":
            raise ExtractionError("simulated malformed extraction for bad.md")
        return real_ingest(*args, **kwargs)

    monkeypatch.setattr(corpus_mod, "ingest", _ingest_or_fail)
    llm = FakeLLM(responses=[_extraction_json(), _extraction_json(),
                             "Acme is based in Seattle [1]."])

    report = run_eval(session=db_session, settings=settings, llm=llm, judge=None,
                      eval_set=eval_set, corpus_dir=str(corpus))

    # the skipped doc is surfaced on the report (not just printed and lost in ingest_corpus)
    assert report.skipped_corpus_docs == ["bad.md"]


def test_run_eval_skipped_corpus_docs_empty_when_clean(db_session, tmp_path):
    """When every doc ingests cleanly, skipped_corpus_docs is empty (no spurious warning)."""
    corpus = _corpus_dir(tmp_path)
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    eval_set = EvalSet(seed_k=8, queries=[
        EvalQuery(id="q1", question="Where is Acme based?", content_type="narrative",
                  relevant_source_ids=["acme.md"], expected_answer_points=["Seattle"],
                  must_cite=True),
    ])
    llm = FakeLLM(responses=[_extraction_json(), _extraction_json(),
                             "Acme is based in Seattle [1]."])

    report = run_eval(session=db_session, settings=settings, llm=llm, judge=None,
                      eval_set=eval_set, corpus_dir=str(corpus))

    assert report.skipped_corpus_docs == []


def test_must_cite_pass_excludes_no_answer_rows():
    """A no_answer_expected query that correctly declines (no citation) must NOT be counted as
    a citation failure, and a must_cite=False query must not be required to cite: must_cite_pass
    averages only over rows where must_cite applies (q.must_cite and not no_answer_expected).

    Hand-built rows make the bug deterministic: under the old "average cited over ALL rows" the
    declining no-answer row drags must_cite_pass to 0.5; correctly scoped it stays 1.0."""
    from stoa.eval.run import QueryRow

    normal = QueryRow(query_id="q1", content_type="narrative")
    normal.cited = True
    normal.must_cite_applies = True                 # must_cite True, answer expected

    no_answer = QueryRow(query_id="q2", content_type="narrative")
    no_answer.cited = False                          # correctly declined → no citation
    no_answer.must_cite_applies = False              # must_cite does NOT apply to a no-answer row

    report = RunReport(rows=[normal, no_answer])
    # Only q1 counts; the declining no-answer row is not a citation failure.
    assert report.aggregate()["must_cite_pass"] == 1.0


def test_must_cite_pass_nan_when_no_applicable_rows():
    """When no row requires a citation, must_cite_pass is NaN (skipped), not a hard 0.0."""
    from stoa.eval.run import QueryRow

    no_answer = QueryRow(query_id="q1", content_type="narrative")
    no_answer.cited = False
    no_answer.must_cite_applies = False
    report = RunReport(rows=[no_answer])
    assert math.isnan(report.aggregate()["must_cite_pass"])


def test_node_seed_recall_averages_over_bridged_rows_only():
    """node_seed_recall (G1's direct proof) is averaged ONLY over queries that carry a bridge and
    resolved a gold node (finite value); a query with no bridge stays NaN and is excluded. The
    denominator is reported as node_seed_recall_n."""
    from stoa.eval.run import QueryRow

    hit = QueryRow(query_id="a", content_type="narrative"); hit.node_seed_recall = 1.0
    miss = QueryRow(query_id="b", content_type="narrative"); miss.node_seed_recall = 0.0
    no_bridge = QueryRow(query_id="c", content_type="narrative")   # NaN → excluded
    rep = RunReport(rows=[hit, miss, no_bridge])
    agg = rep.aggregate()
    assert agg["node_seed_recall"] == 0.5      # (1.0 + 0.0) / 2 — the NaN row is not counted
    assert agg["node_seed_recall_n"] == 2.0    # denominator = bridged rows that resolved a node


def test_node_seed_recall_nan_when_no_bridged_rows():
    """No bridged query → node_seed_recall is NaN (skipped, not a hard 0.0) and its count is 0."""
    from stoa.eval.run import QueryRow
    rep = RunReport(rows=[QueryRow(query_id="a", content_type="narrative")])
    assert math.isnan(rep.aggregate()["node_seed_recall"])
    assert rep.aggregate()["node_seed_recall_n"] == 0.0


def test_aggregate_nan_when_metric_unmeasured(db_session, tmp_path):
    """No named_thing queries in the set → named_thing_hit@1 is NaN (skipped), not 0.0."""
    corpus = _corpus_dir(tmp_path)
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    eval_set = EvalSet(seed_k=8, queries=[
        EvalQuery(id="q1", question="Where is Acme based?", content_type="narrative",
                  relevant_source_ids=["acme.md"], expected_answer_points=["Seattle"],
                  must_cite=True),  # named_thing is None → no named-thing metric measured
    ])
    llm = FakeLLM(responses=[_extraction_json(), _extraction_json(),
                             "Acme is based in Seattle [1]."])

    report = run_eval(session=db_session, settings=settings, llm=llm, judge=None,
                      eval_set=eval_set, corpus_dir=str(corpus))

    assert math.isnan(report.aggregate()["named_thing_hit@1"])


class _StubJudge:
    """Duck-typed judge: faithfulness/coverage both return a perfect verdict."""

    def faithfulness(self, *, answer, context):
        return JudgeVerdict(score=1.0)

    def answer_coverage(self, *, question, answer, expected_points):
        return JudgeVerdict(score=1.0)


def test_score_query_with_stub_judge_populates_quality(db_session, tmp_path):
    """When a judge is supplied, a normal query's faithfulness/coverage get populated."""
    corpus = _corpus_dir(tmp_path)
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    eval_set = EvalSet(seed_k=8, queries=[
        EvalQuery(id="q1", question="Where is Acme based?", content_type="narrative",
                  relevant_source_ids=["acme.md"], expected_answer_points=["Seattle"],
                  must_cite=True),
    ])
    llm = FakeLLM(responses=[_extraction_json(), _extraction_json(),
                             "Acme is based in Seattle [1]."])

    report = run_eval(session=db_session, settings=settings, llm=llm, judge=_StubJudge(),
                      eval_set=eval_set, corpus_dir=str(corpus))

    row = report.rows[0]
    assert row.faithfulness == 1.0
    assert row.coverage == 1.0


def test_score_arm_against_pre_ingested_corpus(db_session, tmp_path):
    """score_arm scores an already-ingested CorpusResult — same row shape as run_eval."""
    corpus = _corpus_dir(tmp_path)
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    llm = FakeLLM(responses=[_extraction_json(), _extraction_json(),
                             "Acme is based in Seattle [1].", "Acme builds widgets [1]."])
    result = ingest_corpus(session=db_session, settings=settings, llm=llm, corpus_dir=str(corpus))
    db_session.flush()
    report = score_arm(session=db_session, settings=settings, llm=llm, judge=None,
                       eval_set=_two_query_set(), corpus=result, config_label="A")
    assert len(report.rows) == 2
    assert report.config_label == "A"
    assert all(r.error is None for r in report.rows)


def test_score_arm_passes_reranker_override_to_retrieve(db_session, tmp_path, monkeypatch):
    """The reranker_override threads down into retrieve() (spied)."""
    import stoa.eval.run as run_mod
    captured = {}
    real_retrieve = run_mod.retrieve

    def _spy(**kw):
        captured["override"] = kw.get("reranker_override")
        return real_retrieve(**kw)
    monkeypatch.setattr(run_mod, "retrieve", _spy)

    corpus = _corpus_dir(tmp_path)
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    llm = FakeLLM(responses=[_extraction_json(), _extraction_json(), "answer [1]."])
    result = ingest_corpus(session=db_session, settings=settings, llm=llm, corpus_dir=str(corpus))
    db_session.flush()
    score_arm(session=db_session, settings=settings, llm=llm, judge=None,
              eval_set=_two_query_set(), corpus=result, config_label="B",
              reranker_override="off")
    assert captured["override"] == "off"


def test_run_eval_still_works_after_refactor(db_session, tmp_path):
    """run_eval's external contract is unchanged (recomposed from ingest_corpus + score_arm)."""
    corpus = _corpus_dir(tmp_path)
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    llm = FakeLLM(responses=[_extraction_json(), _extraction_json(),
                             "Acme is based in Seattle [1].", "Acme builds widgets [1]."])
    report = run_eval(session=db_session, settings=settings, llm=llm, judge=None,
                      eval_set=_two_query_set(), corpus_dir=str(corpus))
    assert len(report.rows) == 2


def _seed_synonym_brain(db_session):
    """A brain with a node stored under a canonical name ('Automobile') plus a chunk that refers to
    it ONLY by a synonym ('car', no 'automobile' substring), embedded near the node — the minimal
    G1 synonym-bridge scenario, driven through the real retrieve() path via _score_query."""
    from stoa.repository import create_brain
    from stoa.models import Source, Chunk, Node
    b = create_brain(db_session, name="B"); db_session.flush()
    src = Source(brain_id=b.id, title="cars.md", storage_uri="mem://c")
    db_session.add(src); db_session.flush()
    emb = FakeLLM(responses=[]).embed("Automobile vehicle")
    chunk_text = "The car is parked outside and it is very fast."
    assert "automobile" not in chunk_text.lower()            # synonym only — not a substring seed
    db_session.add(Chunk(brain_id=b.id, source_id=src.id, ordinal=0, text=chunk_text, embedding=emb))
    car = Node(brain_id=b.id, name="Automobile", type="thing", embedding=emb)
    db_session.add(car); db_session.flush()
    return b, src, car


def test_score_query_node_seed_recall_on_vs_off(db_session):
    """The DIRECT G1 proof: with vector node-seeding ON the gold canonical node IS seeded into the
    walk (node_seed_recall 1.0); with it OFF the synonym reference is missed (0.0) — the win the
    source-level metric can mask."""
    from stoa.eval.run import _score_query
    from stoa.eval.fixtures import EvalQuery, GoldBridge
    b, src, car = _seed_synonym_brain(db_session)
    q = EvalQuery(id="syn", question="Automobile vehicle", content_type="narrative",
                  relevant_source_ids=["cars.md"], must_cite=False,
                  bridge=GoldBridge(canonical_name="Automobile", synonym_phrase="car",
                                    establishing_doc="cars.md", synonym_doc="cars.md"))
    sbl = {"cars.md": str(src.id)}
    row_on = _score_query(db_session, Settings(_env_file=None, retrieval_seed_vector=True),
                          FakeLLM(responses=["The car is fast [1]."]), None, 5, q, b.id, sbl)
    assert row_on.node_seed_recall == 1.0
    row_off = _score_query(db_session, Settings(_env_file=None, retrieval_seed_vector=False),
                           FakeLLM(responses=["The car is fast [1]."]), None, 5, q, b.id, sbl)
    assert row_off.node_seed_recall == 0.0


def test_score_query_node_seed_recall_nan_without_bridge_or_node(db_session):
    """A query with no bridge, and a bridge whose canonical_name matches no node, both leave
    node_seed_recall NaN (skipped) — never a spurious 0.0."""
    import math as _m
    from stoa.eval.run import _score_query
    from stoa.eval.fixtures import EvalQuery, GoldBridge
    b, src, car = _seed_synonym_brain(db_session)
    sbl = {"cars.md": str(src.id)}
    s = Settings(_env_file=None, retrieval_seed_vector=True)
    no_bridge = EvalQuery(id="nb", question="Automobile vehicle", content_type="narrative",
                          relevant_source_ids=["cars.md"], must_cite=False)
    row_nb = _score_query(db_session, s, FakeLLM(responses=["x [1]."]), None, 5, no_bridge, b.id, sbl)
    assert _m.isnan(row_nb.node_seed_recall)
    absent = EvalQuery(id="ab", question="Automobile vehicle", content_type="narrative",
                       relevant_source_ids=["cars.md"], must_cite=False,
                       bridge=GoldBridge(canonical_name="Nonexistent Entity"))
    row_ab = _score_query(db_session, s, FakeLLM(responses=["x [1]."]), None, 5, absent, b.id, sbl)
    assert _m.isnan(row_ab.node_seed_recall)


def test_score_query_populates_cost_and_latency(db_session, tmp_path):
    """A scored query carries call/token/latency fields (eval-only instrumentation).
    With FakeLLM these are small but present and finite."""
    from stoa.eval.corpus import ingest_corpus
    from stoa.eval.run import score_arm
    corpus = _corpus_dir(tmp_path)
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    llm = FakeLLM(responses=[_extraction_json(), _extraction_json(), "Acme is in Seattle [1]."])
    result = ingest_corpus(session=db_session, settings=settings, llm=llm, corpus_dir=str(corpus))
    db_session.flush()
    report = score_arm(session=db_session, settings=settings, llm=llm, judge=None,
                       eval_set=_two_query_set(), corpus=result, config_label="A")
    row = report.rows[0]
    assert row.query_output_tokens >= 0     # finite, populated (FakeLLM reports none → counted via tokens)
    assert row.query_wall_ms >= 0.0
    # the corpus carries per-document usage totals
    assert result.doc_usage  # non-empty dict label -> UsageTotals
