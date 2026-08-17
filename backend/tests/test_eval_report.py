from stoa.eval.run import RunReport, QueryRow
from stoa.eval.report import render_markdown, to_json, compare_runs


def _report(label, rows):
    rep = RunReport(config_label=label)
    for r in rows:
        rep.rows.append(r)
        rep.by_content_type.setdefault(r.content_type, []).append(r)
    return rep


def test_render_markdown_includes_aggregate_and_slices():
    rep = _report("baseline", [
        QueryRow(query_id="q1", content_type="email", seed_recall=1.0, context_recall=1.0, cited=True),
        QueryRow(query_id="q2", content_type="transcript", seed_recall=0.0, context_recall=0.0, cited=True),
    ])
    md = render_markdown(rep)
    assert "baseline" in md
    assert "seed_recall@k" in md
    assert "email" in md and "transcript" in md   # per-slice section


def test_to_json_roundtrips_aggregate():
    rep = _report("c", [QueryRow(query_id="q1", content_type="email", seed_recall=0.5, context_recall=0.5)])
    blob = to_json(rep)
    assert blob["config_label"] == "c"
    assert blob["aggregate"]["seed_recall@k"] == 0.5
    assert blob["skipped_corpus_docs"] == []   # clean run carries an empty list


def test_render_markdown_warns_on_skipped_corpus_docs():
    """A non-empty skipped_corpus_docs must surface as a visible warning naming the file(s)."""
    rep = _report("baseline", [
        QueryRow(query_id="q1", content_type="email", seed_recall=1.0, context_recall=1.0, cited=True),
    ])
    rep.skipped_corpus_docs = ["bad.md", "broken.pdf"]
    md = render_markdown(rep)
    assert "skipped" in md.lower()
    assert "bad.md" in md and "broken.pdf" in md


def test_render_markdown_no_skip_warning_when_clean():
    """The empty-skipped path must render identically to before (no warning block)."""
    rows = [QueryRow(query_id="q1", content_type="email", seed_recall=1.0, context_recall=1.0, cited=True)]
    clean = _report("baseline", rows)            # skipped_corpus_docs defaults to []
    assert "skipped" not in render_markdown(clean).lower()


def test_to_json_includes_skipped_corpus_docs():
    rep = _report("c", [QueryRow(query_id="q1", content_type="email", seed_recall=0.5)])
    rep.skipped_corpus_docs = ["bad.md"]
    assert to_json(rep)["skipped_corpus_docs"] == ["bad.md"]


def test_aggregate_includes_passage_and_all_recall_keys():
    from stoa.eval.run import RunReport, QueryRow
    r = QueryRow(query_id="q", content_type="spec")
    r.all_recall = 1.0
    r.passage_recall = 0.5
    r.all_passage_recall = 0.0
    rep = RunReport(rows=[r])
    agg = rep.aggregate()
    assert agg["all_recall@k"] == 1.0
    assert agg["passage_recall@k"] == 0.5
    assert agg["all_passage_recall@k"] == 0.0


def test_node_seed_recall_surfaced_in_report():
    """node_seed_recall lands in both the aggregate and the per-query JSON rows, and renders in the
    markdown aggregate table (it is REPORTED, not gated)."""
    r = QueryRow(query_id="q1", content_type="narrative", context_recall=1.0)
    r.node_seed_recall = 1.0
    rep = RunReport(rows=[r])
    blob = to_json(rep)
    assert blob["aggregate"]["node_seed_recall"] == 1.0
    assert blob["aggregate"]["node_seed_recall_n"] == 1.0
    assert blob["rows"][0]["node_seed_recall"] == 1.0
    assert "node_seed_recall" in render_markdown(rep)


def test_report_surfaces_cost_latency_and_relevancy():
    from stoa.eval.run import RunReport, QueryRow
    from stoa.eval.report import render_markdown, to_json
    r = QueryRow(query_id="q1", content_type="spec", context_recall=1.0)
    r.answer_relevancy = 0.9
    r.query_llm_calls = 3
    r.query_output_tokens = 200
    r.query_wall_ms = 1234.5
    rep = RunReport(rows=[r])
    agg = rep.aggregate()
    assert agg["answer_relevancy"] == 0.9
    assert agg["query_llm_calls"] == 3
    assert agg["query_output_tokens"] == 200
    md = render_markdown(rep)
    assert "answer_relevancy" in md
    assert "query" in md.lower()           # a cost/latency line is rendered
    blob = to_json(rep)
    assert "answer_relevancy" in blob["aggregate"]


def test_report_renders_per_doc_ingest_cost():
    from stoa.eval.run import RunReport, QueryRow
    from stoa.eval.report import render_markdown, to_json
    from stoa.eval.usage import UsageTotals
    rep = RunReport(rows=[QueryRow(query_id="q1", content_type="spec", context_recall=1.0)])
    rep.doc_usage = {
        "big.md": UsageTotals(input_tokens=30000, output_tokens=2000, calls=40),
        "small.md": UsageTotals(input_tokens=8000, output_tokens=500, calls=12),
    }
    md = render_markdown(rep)
    assert "ingest" in md.lower()
    assert "big.md" in md               # the costliest doc is named
    # to_json carries a compact ingest-cost summary for the baseline/inspection
    blob = to_json(rep)
    assert "ingest_cost" in blob
    assert blob["ingest_cost"]["max_doc_tokens"] == 32000   # big.md total (30000+2000)


def test_report_ingest_cost_empty_when_no_doc_usage():
    # A reused-brain run has empty doc_usage → no ingest section rendered, no crash.
    from stoa.eval.run import RunReport, QueryRow
    from stoa.eval.report import render_markdown, to_json
    rep = RunReport(rows=[QueryRow(query_id="q1", content_type="spec")])
    md = render_markdown(rep)          # must not raise
    blob = to_json(rep)
    assert blob["ingest_cost"]["n_docs"] == 0


def test_compare_runs_reports_mcnemar_diff():
    # B fixes q2 (A fail → B pass), nothing broken
    a = _report("A", [
        QueryRow(query_id="q1", content_type="email", context_recall=1.0),
        QueryRow(query_id="q2", content_type="email", context_recall=0.0),
    ])
    b = _report("B", [
        QueryRow(query_id="q1", content_type="email", context_recall=1.0),
        QueryRow(query_id="q2", content_type="email", context_recall=1.0),
    ])
    diff = compare_runs(a, b)
    assert diff["b_fixed"] == 1
    assert diff["b_broke"] == 0
    assert "p_value" in diff
