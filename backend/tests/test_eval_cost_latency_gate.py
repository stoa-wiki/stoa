import math

from stoa.eval.run import RunReport, QueryRow
from stoa.eval.usage import UsageTotals
from stoa.eval.baseline import cost_latency_gate


def _rep_with_cost(calls, out_tokens):
    r = QueryRow(query_id="q1", content_type="spec")
    r.query_llm_calls = calls
    r.query_output_tokens = out_tokens
    return RunReport(rows=[r])


def test_cost_latency_gate_passes_within_budget():
    rep = _rep_with_cost(calls=3, out_tokens=800)
    g = cost_latency_gate(rep, max_query_llm_calls=6, max_query_output_tokens=3000,
                          max_ingest_doc_tokens=80000)
    assert g.passed is True
    assert g.violations == []


def test_cost_latency_gate_fails_on_too_many_calls():
    rep = _rep_with_cost(calls=9, out_tokens=800)
    g = cost_latency_gate(rep, max_query_llm_calls=6, max_query_output_tokens=3000,
                          max_ingest_doc_tokens=80000)
    assert g.passed is False
    assert any("llm_calls" in v for v in g.violations)


def test_cost_latency_gate_fails_on_ingest_doc_over_ceiling():
    rep = _rep_with_cost(calls=3, out_tokens=800)
    rep.doc_usage = {"huge.md": UsageTotals(input_tokens=90000, output_tokens=5000, calls=10)}
    g = cost_latency_gate(rep, max_query_llm_calls=6, max_query_output_tokens=3000,
                          max_ingest_doc_tokens=80000)
    assert g.passed is False
    assert any("huge.md" in v for v in g.violations)


def test_cost_latency_gate_skips_missing_metrics():
    # A report with zero-cost rows (FakeLLM) has 0 calls/tokens; a 0 must not spuriously fail
    # (0 is within any positive ceiling), and a missing doc_usage is simply not gated.
    rep = _rep_with_cost(calls=0, out_tokens=0)
    g = cost_latency_gate(rep, max_query_llm_calls=6, max_query_output_tokens=3000,
                          max_ingest_doc_tokens=80000)
    assert g.passed is True


def test_cost_latency_gate_passes_at_exact_ceiling():
    # Strict '>' means a value exactly AT the ceiling passes (at-budget = ok). Lock it so a
    # future '>=' typo can't silently start failing every at-budget run.
    rep = _rep_with_cost(calls=6, out_tokens=3000)
    rep.doc_usage = {"edge.md": UsageTotals(input_tokens=80000, output_tokens=0, calls=1)}
    g = cost_latency_gate(rep, max_query_llm_calls=6, max_query_output_tokens=3000,
                          max_ingest_doc_tokens=80000)
    assert g.passed is True
    assert g.violations == []
