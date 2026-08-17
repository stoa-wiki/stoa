"""Render a RunReport (markdown for humans, JSON for the committed baseline) and a paired
A/B comparison (McNemar on the same queries). Trade-off comparison is a first-class output."""
from __future__ import annotations

import math

from stoa.eval.metrics import mcnemar
from stoa.eval.run import RunReport


def _fmt(x: float) -> str:
    return "n/a" if isinstance(x, float) and math.isnan(x) else f"{x:.3f}"


def to_json(report: RunReport) -> dict:
    return {
        "config_label": report.config_label,
        "aggregate": report.aggregate(),
        "by_content_type": {
            ct: _slice_aggregate(rows) for ct, rows in report.by_content_type.items()
        },
        "by_multi_hop": {
            k: _slice_aggregate(rows) for k, rows in report.by_multi_hop.items()
        },
        "skipped_corpus_docs": report.skipped_corpus_docs,
        "ingest_cost": _ingest_cost_summary(report),
        "rows": [
            {"id": r.query_id, "content_type": r.content_type,
             "seed_recall": r.seed_recall, "context_recall": r.context_recall,
             "ndcg": r.ndcg, "cited": r.cited, "declined_correctly": r.declined_correctly,
             "faithfulness": r.faithfulness,
             "coverage": r.coverage, "seed_source_ids": r.seed_source_ids,
             "seed_source_titles": r.seed_source_titles,
             "all_recall": r.all_recall, "passage_recall": r.passage_recall,
             "all_passage_recall": r.all_passage_recall,
             "node_seed_recall": r.node_seed_recall,
             "answer_relevancy": r.answer_relevancy,
             "query_llm_calls": r.query_llm_calls,
             "query_input_tokens": r.query_input_tokens,
             "query_output_tokens": r.query_output_tokens,
             "query_wall_ms": r.query_wall_ms}
            for r in report.rows
        ],
    }


def _slice_aggregate(rows) -> dict:
    sub = RunReport(rows=list(rows))
    agg = sub.aggregate()
    agg["n"] = len(rows)
    return agg


def _ingest_cost_summary(report) -> dict:
    """Compact per-document ingest-cost rollup from report.doc_usage. Empty-safe."""
    usages = list((getattr(report, "doc_usage", {}) or {}).values())
    tokens = [getattr(u, "total_tokens", 0) for u in usages]
    if not tokens:
        return {"n_docs": 0, "total_tokens": 0, "max_doc_tokens": 0, "mean_doc_tokens": 0.0}
    return {"n_docs": len(tokens), "total_tokens": sum(tokens),
            "max_doc_tokens": max(tokens), "mean_doc_tokens": sum(tokens) / len(tokens)}


def render_markdown(report: RunReport) -> str:
    agg = report.aggregate()
    lines = [f"## stoa eval — config: {report.config_label or '(unlabeled)'}", "",
             "| metric | value |", "|---|---|"]
    for k, v in agg.items():
        lines.append(f"| {k} | {_fmt(v)} |")
    lines += ["", "### Per content type (slices = signal, not gate)", "",
              "| content_type | n | seed_recall@k | context_recall@k | ndcg@k |", "|---|---|---|---|---|"]
    for ct, rows in sorted(report.by_content_type.items()):
        s = _slice_aggregate(rows)
        lines.append(f"| {ct} | {s['n']} | {_fmt(s['seed_recall@k'])} | "
                     f"{_fmt(s['context_recall@k'])} | {_fmt(s['ndcg@k'])} |")
    lines += ["", "### Cost / latency (per query; wall-clock reported, not gated)", "",
              "| metric | value |", "|---|---|",
              f"| query_llm_calls (mean) | {_fmt(agg.get('query_llm_calls', float('nan')))} |",
              f"| query_output_tokens (mean) | {_fmt(agg.get('query_output_tokens', float('nan')))} |",
              f"| query_wall_ms (mean) | {_fmt(agg.get('query_wall_ms', float('nan')))} |",
              f"| answer_relevancy (mean) | {_fmt(agg.get('answer_relevancy', float('nan')))} |"]
    # Per-document ingest cost — the headline "cost-per-document at ingest" number. Only
    # rendered when docs were ingested (a reused-brain run has empty doc_usage → nothing extra).
    _ic = _ingest_cost_summary(report)
    if _ic["n_docs"]:
        # costliest doc by total tokens (for the ingest-cost-per-document budget)
        _worst = max(report.doc_usage.items(), key=lambda kv: getattr(kv[1], "total_tokens", 0))
        lines += ["", "### Ingest cost per document (gated ≤ 80,000 tokens/doc)", "",
                  "| metric | value |", "|---|---|",
                  f"| docs ingested | {_ic['n_docs']} |",
                  f"| mean tokens/doc | {_ic['mean_doc_tokens']:.0f} |",
                  f"| max tokens/doc | {_ic['max_doc_tokens']} ({_worst[0]}) |",
                  f"| total ingest tokens | {_ic['total_tokens']} |"]
    # Surface skipped corpus docs as a loud warning above the metrics — they make results
    # incomplete and INVALIDATE an A/B compare if the skips differ between runs. Empty list →
    # nothing extra is rendered (output unchanged from a clean run).
    if report.skipped_corpus_docs:
        n = len(report.skipped_corpus_docs)
        names = ", ".join(report.skipped_corpus_docs)
        warning = (f"> ⚠️ {n} corpus document(s) SKIPPED during ingest (results may be "
                   f"incomplete; an A/B compare is invalid if skips differ between runs): {names}")
        lines = [warning, ""] + lines
    return "\n".join(lines)


def compare_runs(a: RunReport, b: RunReport) -> dict:
    """Paired A/B over the same query ids: McNemar on each query's pass/fail + metric deltas."""
    a_by_id = {r.query_id: r for r in a.rows}
    b_by_id = {r.query_id: r for r in b.rows}
    common = [qid for qid in a_by_id if qid in b_by_id]
    a_pass = [a_by_id[qid].passed() for qid in common]
    b_pass = [b_by_id[qid].passed() for qid in common]
    mc = mcnemar(a_pass, b_pass)
    a_agg, b_agg = a.aggregate(), b.aggregate()
    deltas = {k: _delta(a_agg.get(k), b_agg.get(k)) for k in a_agg}
    fixed = [qid for qid in common if not a_by_id[qid].passed() and b_by_id[qid].passed()]
    broke = [qid for qid in common if a_by_id[qid].passed() and not b_by_id[qid].passed()]
    return {"n_compared": len(common), "b_fixed": mc.b_fixed, "b_broke": mc.b_broke,
            "p_value": mc.p_value, "fixed_query_ids": fixed, "broke_query_ids": broke,
            "metric_deltas": deltas}


def _delta(a, b):
    if a is None or b is None or (isinstance(a, float) and math.isnan(a)) or \
       (isinstance(b, float) and math.isnan(b)):
        return None
    return b - a


def _fmt_functional(x) -> str:
    if isinstance(x, bool):
        return "yes" if x else "NO"
    if isinstance(x, float):
        return "n/a" if math.isnan(x) else f"{x:.3f}"
    return str(x)


def render_functional_gate(results, run_eval_cells=None) -> str:
    """The per-feature PASS/FAIL readout for the functional exit gate (Arm 1, deterministic tier).

    `results` is a list of stoa.eval.functional.FunctionalGateResult (duck-typed: .feature/.title/.metrics +
    .gate.passed/.gate.violations + .run_eval). `run_eval_cells` is the FULL list of RUN_EVAL cells NOT
    covered by this tier (incl. cells like G1 that have no deterministic feature result); when omitted it
    falls back to the union of each result's own `run_eval`. Mirrors render_markdown's shape."""
    lines = ["## stoa functional-gate — DETERMINISTIC tier (Arm 1)", "",
             "| feature | verdict | key metrics |", "|---|---|---|"]
    for r in results:
        verdict = "PASS" if r.gate.passed else "FAIL"
        metrics = ", ".join(f"{k}={_fmt_functional(v)}" for k, v in r.metrics.items())
        lines.append(f"| {r.title} | {verdict} | {metrics} |")
    for r in results:
        if not r.gate.passed:
            lines += ["", f"### {r.title} — FAIL"]
            for viol in r.gate.violations:
                lines.append(f"  - {viol}")
    if run_eval_cells is None:
        run_eval_cells = []
        for r in results:
            for c in getattr(r, "run_eval", []):
                if c not in run_eval_cells:
                    run_eval_cells.append(c)
    lines += ["", "### RUN_EVAL cells NOT covered by this deterministic tier (orchestrator's real-Bedrock run)"]
    for cell in run_eval_cells:
        lines.append(f"  - [ ] {cell}")
    verdicts = [f"{r.feature}={'PASS' if r.gate.passed else 'FAIL'}" for r in results]
    overall = "PASS" if all(r.gate.passed for r in results) else "FAIL"
    lines += ["", f"OVERALL: {overall}  ({'  '.join(verdicts)})"]
    return "\n".join(lines)
