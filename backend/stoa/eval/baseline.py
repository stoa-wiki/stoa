"""Two gates over a committed baseline.json:
  - correctness_gate: labeled — fail if a hard metric (seed/context recall@k, named-thing
    Hit@1, must-cite, decline-rate) drops more than `tolerance` below baseline. (Judge scores are
    reported, not gated — they're noisy.)
  - regression_gate: label-free — fail if a query's retrieved seed SOURCE-TITLE set drifts from
    the baseline's by more than `1 - min_jaccard`. Keyed on titles (stable corpus filenames), not
    per-ingest Source UUIDs. Catches unintended reshuffles with no labels/LLM.

The baseline is written as STRICT-valid JSON (RFC 8259): `report.to_json()` can emit raw
`math.nan` floats (e.g. an undefined named-thing/coverage metric), and Python's json would
otherwise serialize those as bare `NaN` tokens — fine for Python's own json.load but invalid
for jq/JS/Go/CI linters reading the committed baseline.json. `save_baseline` converts every
NaN to JSON null at the serialization boundary (and passes allow_nan=False so any stray
non-finite float fails loudly rather than writing a non-standard token). On read-back those
nulls arrive as Python None; the gates treat a None (or NaN) baseline metric as "not gated".
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

from stoa.eval.report import to_json
from stoa.eval.run import RunReport

# Hard-gated metrics (higher = better; a drop beyond tolerance fails). Judge metrics excluded.
# decline_rate is a hard gate (a no-answer query must DECLINE, not confabulate — "no silent
# failures"); a run with no null queries has decline_rate NaN, so it's not-gated there.
_GATED = ("seed_recall@k", "context_recall@k", "named_thing_hit@1", "must_cite_pass", "decline_rate")


@dataclass
class GateResult:
    passed: bool
    violations: list[str] = field(default_factory=list)


def _nan_to_none(obj):
    """Recursively replace any NaN/Inf float with None so the result is strict-JSON-safe.

    Walks dicts/lists (the shapes to_json() produces); leaves everything else untouched.
    A non-finite float (NaN, +Inf, -Inf) → None (which serializes to JSON null)."""
    if isinstance(obj, float):
        return None if not math.isfinite(obj) else obj
    if isinstance(obj, dict):
        return {k: _nan_to_none(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_nan_to_none(v) for v in obj]
    return obj


def save_baseline(report: RunReport, path: str) -> None:
    """Write the report as strict-valid JSON: NaN/Inf → null at the boundary, and
    allow_nan=False so any non-finite float that slipped through raises instead of emitting a
    non-standard `NaN`/`Infinity` token (which would break jq/JS/Go/CI readers)."""
    blob = _nan_to_none(to_json(report))
    with open(path, "w") as fh:
        json.dump(blob, fh, indent=2, sort_keys=True, allow_nan=False)


def load_baseline(path: str) -> dict:
    """Read the committed baseline. JSON null read back as Python None (gates treat it as
    not-gated, same as a NaN baseline)."""
    with open(path) as fh:
        return json.load(fh)


def correctness_gate(report: RunReport, baseline: dict, tolerance: float = 0.05,
                     slice_thresholds: dict | None = None) -> GateResult:
    """Fail a gated metric when its current value drops more than `tolerance` ABSOLUTE points
    below baseline. A None/NaN baseline (or a NaN current value) is skipped, not gated —
    there's nothing to compare against.

    `slice_thresholds` (optional) adds ABSOLUTE per-slice FLOORS on top of the baseline check
    (content-type floors + the multi-hop slice floor). Its keys are
    `(axis, slice_name, metric)` where `axis` is `"content_type"` or `"multi_hop"`; the value is
    the floor. An absent slice (no rows) or an unmeasurable (None/NaN) slice value is NOT gated."""
    cur = report.aggregate()
    base = baseline.get("aggregate", {})
    violations: list[str] = []
    for metric in _GATED:
        b, c = base.get(metric), cur.get(metric)
        if b is None or c is None:               # missing or null (was NaN) baseline → not gated
            continue
        if isinstance(b, float) and (b != b):    # NaN baseline → not gated (robust if read raw)
            continue
        if isinstance(c, float) and (c != c):    # NaN current → nothing to compare against
            continue
        if c < b - tolerance:
            violations.append(
                f"{metric}: {c:.3f} < threshold {b - tolerance:.3f} (baseline {b:.3f} - tol {tolerance})"
            )
    if slice_thresholds:
        for (axis, slice_name, metric), floor in slice_thresholds.items():
            buckets = report.by_content_type if axis == "content_type" else report.by_multi_hop
            rows = buckets.get(slice_name, [])
            if not rows:
                continue                       # absent slice → not gated
            val = RunReport(rows=list(rows)).aggregate().get(metric)
            if val is None or (isinstance(val, float) and math.isnan(val)):
                continue                       # unmeasurable → not gated
            if val < floor:
                violations.append(f"slice {axis}={slice_name} {metric}: {val:.3f} < floor {floor}")
    return GateResult(passed=not violations, violations=violations)


def cost_latency_gate(report, *, max_query_llm_calls: int, max_query_output_tokens: int,
                      max_ingest_doc_tokens: int) -> GateResult:
    """Absolute token/call ceilings — NOT %-of-baseline. Per-query mean calls +
    output tokens, and per-document ingest total tokens. A 0/absent metric is within any
    positive ceiling, so a FakeLLM run (no usage) passes trivially — real budgets bite only
    under a real provider. Wall-clock is NOT gated here (reported only)."""
    agg = report.aggregate()
    violations: list[str] = []
    calls = agg.get("query_llm_calls")
    if calls is not None and not (isinstance(calls, float) and math.isnan(calls)) \
            and calls > max_query_llm_calls:
        violations.append(f"query_llm_calls {calls:.1f} > ceiling {max_query_llm_calls}")
    out = agg.get("query_output_tokens")
    if out is not None and not (isinstance(out, float) and math.isnan(out)) \
            and out > max_query_output_tokens:
        violations.append(f"query_output_tokens {out:.0f} > ceiling {max_query_output_tokens}")
    for name, totals in report.doc_usage.items():
        tot = getattr(totals, "total_tokens", 0)
        if tot > max_ingest_doc_tokens:
            violations.append(f"ingest doc {name}: {tot} tokens > ceiling {max_ingest_doc_tokens}")
    return GateResult(passed=not violations, violations=violations)


def judge_floor_gate(report, *, floor: float = 0.80) -> GateResult:
    """Two-tier LLM-judge gate: an ABSOLUTE catastrophic floor on faithfulness +
    answer-coverage. Fine-grained values ABOVE the floor are reported, not gated (judge scores
    are noisy run-to-run — a 0.96→0.94 wobble must not fail). A drop BELOW the floor is real
    breakage (a hallucination/omission spike) and fails. A NaN/absent metric (no judge ran) is
    not gated. This is absolute (baseline-independent), unlike correctness_gate's relative drop."""
    agg = report.aggregate()
    violations: list[str] = []
    for metric in ("faithfulness", "coverage"):
        val = agg.get(metric)
        if val is None or (isinstance(val, float) and math.isnan(val)):
            continue                       # unmeasured (no judge) → not gated
        if val < floor:
            violations.append(f"{metric}: {val:.3f} < catastrophic floor {floor} "
                              f"(real breakage, not judge noise)")
    return GateResult(passed=not violations, violations=violations)


def regression_gate(report: RunReport, baseline: dict, min_jaccard: float = 0.8) -> GateResult:
    """Label-free drift gate: each query's retrieved seed SOURCE-TITLE set must stay within
    `min_jaccard` of the baseline's. Titles (corpus filenames) are stable across re-ingests, unlike
    per-ingest Source UUIDs — so an ingestion-touching change with equivalent retrieval still
    matches. A baseline row that predates the seed-title format (no `seed_source_titles`) can't be
    compared on stable identity: it is SKIPPED with a loud note (never a silent pass or a spurious
    UUID-drift fail) — re-save the baseline (`--save-baseline`) to gate it."""
    base_rows = {r["id"]: r for r in baseline.get("rows", []) if "id" in r}
    violations: list[str] = []
    stale_ids: list[str] = []
    for row in report.rows:
        if row.query_id not in base_rows:   # new query / no baseline yet → not gated
            continue
        brow = base_rows[row.query_id]
        if "seed_source_titles" not in brow:   # pre-title-format row → can't compare stable identity
            stale_ids.append(row.query_id)
            continue
        base_ids = set(brow.get("seed_source_titles", []))
        cur_ids = set(row.seed_source_titles)
        if not base_ids and not cur_ids:
            continue
        union = base_ids | cur_ids
        jac = len(base_ids & cur_ids) / len(union) if union else 1.0
        if jac < min_jaccard:
            violations.append(f"{row.query_id}: seed-title Jaccard {jac:.2f} < {min_jaccard}")
    if stale_ids:
        violations.append(
            f"baseline predates the seed-title format (no seed_source_titles) for {len(stale_ids)} quer"
            f"{'y' if len(stale_ids)==1 else 'ies'}: {', '.join(sorted(stale_ids))} — "
            f"re-save the baseline with --save-baseline to gate seed-title drift.")
    return GateResult(passed=not violations, violations=violations)
