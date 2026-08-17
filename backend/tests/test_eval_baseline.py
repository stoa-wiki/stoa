import json
import math

import pytest

from stoa.eval.run import RunReport, QueryRow
from stoa.eval.baseline import save_baseline, load_baseline, correctness_gate, regression_gate


def _rep(rows):
    rep = RunReport(config_label="x")
    for r in rows:
        rep.rows.append(r)
        rep.by_content_type.setdefault(r.content_type, []).append(r)
    return rep


def test_save_and_load_baseline_roundtrip(tmp_path):
    rep = _rep([QueryRow(query_id="q1", content_type="email", seed_recall=0.8, context_recall=0.9,
                         cited=True, seed_source_ids=["s1", "s2"])])
    path = tmp_path / "baseline.json"
    save_baseline(rep, str(path))
    loaded = load_baseline(str(path))
    assert loaded["aggregate"]["seed_recall@k"] == 0.8


def test_correctness_gate_fails_on_recall_regression(tmp_path):
    base = _rep([QueryRow(query_id="q1", content_type="email", seed_recall=0.90, context_recall=0.90, cited=True)])
    path = tmp_path / "baseline.json"; save_baseline(base, str(path))
    # new run regresses seed recall well beyond tolerance
    worse = _rep([QueryRow(query_id="q1", content_type="email", seed_recall=0.50, context_recall=0.50, cited=True)])
    result = correctness_gate(worse, load_baseline(str(path)), tolerance=0.05)
    assert result.passed is False
    assert any("seed_recall" in v for v in result.violations)


def test_correctness_gate_passes_within_tolerance(tmp_path):
    base = _rep([QueryRow(query_id="q1", content_type="email", seed_recall=0.90, context_recall=0.90, cited=True)])
    path = tmp_path / "baseline.json"; save_baseline(base, str(path))
    same = _rep([QueryRow(query_id="q1", content_type="email", seed_recall=0.88, context_recall=0.90, cited=True)])
    result = correctness_gate(same, load_baseline(str(path)), tolerance=0.05)
    assert result.passed is True


def test_regression_gate_detects_result_set_drift(tmp_path):
    base = _rep([QueryRow(query_id="q1", content_type="email", seed_source_titles=["s1", "s2", "s3"])])
    path = tmp_path / "baseline.json"; save_baseline(base, str(path))
    moved = _rep([QueryRow(query_id="q1", content_type="email", seed_source_titles=["s1", "s9", "s8"])])
    result = regression_gate(moved, load_baseline(str(path)), min_jaccard=0.8)
    assert result.passed is False     # Jaccard(s1,s2,s3 / s1,s9,s8) = 1/5 = 0.2 < 0.8
    assert "q1" in " ".join(result.violations)


def test_baseline_json_is_strict_valid(tmp_path):
    # A bare QueryRow leaves named_thing_hit1 / must_cite_pass etc. as math.nan, so the
    # report's aggregate carries NaN floats. The on-disk baseline.json MUST be strict-valid
    # JSON (RFC 8259) — no bare `NaN`/`Infinity` tokens — so jq/JS/Go/CI readers can parse it.
    rep = _rep([QueryRow(query_id="q1", content_type="email")])  # all-NaN metrics
    path = tmp_path / "baseline.json"
    save_baseline(rep, str(path))

    text = path.read_text()
    # (a) no non-standard JSON constants written to disk
    assert "NaN" not in text
    assert "Infinity" not in text
    # (b) re-parses with a STRICT parser that rejects the non-standard constants outright
    def _reject(_const):  # parse_constant fires on NaN/Infinity/-Infinity
        raise AssertionError("baseline.json contains a non-standard JSON constant")
    loaded = json.loads(text, parse_constant=_reject)
    # the NaN aggregate landed as JSON null → Python None, and gates treat it as not-gated
    assert loaded["aggregate"]["named_thing_hit@1"] is None
    # a None baseline metric must not trip the correctness gate (not gated)
    cur = _rep([QueryRow(query_id="q1", content_type="email")])
    assert correctness_gate(cur, loaded).passed is True


def test_regression_gate_skips_new_query():
    # Baseline knows q1 only. Current run repeats q1 with the SAME seed set (no drift) and adds
    # a brand-new q2 — q2 has no baseline row, so it must be skipped, NOT counted as a regression.
    baseline = {"rows": [{"id": "q1", "seed_source_titles": ["s1", "s2", "s3"]}]}
    cur = _rep([
        QueryRow(query_id="q1", content_type="email", seed_source_titles=["s1", "s2", "s3"]),
        QueryRow(query_id="q2", content_type="email", seed_source_titles=["s7", "s8"]),
    ])
    result = regression_gate(cur, baseline, min_jaccard=0.8)
    assert result.passed is True
    assert result.violations == []


def test_regression_gate_passes_on_empty_baseline():
    # An empty/corrupt baseline that parsed to {} or {"rows": []} has no baseline rows for any
    # query — every query is "new", so the gate must pass rather than fake a full regression.
    cur = _rep([
        QueryRow(query_id="q1", content_type="email", seed_source_titles=["s1", "s2"]),
        QueryRow(query_id="q2", content_type="email", seed_source_titles=["s3"]),
    ])
    assert regression_gate(cur, {}).passed is True
    assert regression_gate(cur, {"rows": []}).passed is True


def test_regression_gate_ignores_baseline_row_missing_id():
    # A hand-edited baseline row missing its `id` key must not raise a bare KeyError; the gate
    # ignores that row and still evaluates the valid one (q1 here drifts → flagged).
    baseline = {"rows": [
        {"seed_source_titles": ["x1", "x2"]},                    # no "id" — must be skipped, no KeyError
        {"id": "q1", "seed_source_titles": ["s1", "s2", "s3"]},
    ]}
    cur = _rep([QueryRow(query_id="q1", content_type="email", seed_source_titles=["s1", "s9", "s8"])])
    result = regression_gate(cur, baseline, min_jaccard=0.8)
    assert result.passed is False     # q1 Jaccard(s1,s2,s3 / s1,s9,s8) = 1/5 = 0.2 < 0.8
    assert "q1" in " ".join(result.violations)


def test_regression_gate_flags_pre_title_baseline_without_titles():
    # A baseline row with only UUID seed_source_ids (pre-title-format) can't be compared on stable
    # identity: the gate must FAIL LOUDLY with an actionable "re-save the baseline" note — not
    # silently pass, not spuriously fail on UUID drift.
    baseline = {"rows": [{"id": "q1", "seed_source_ids": ["old-uuid-1", "old-uuid-2"]}]}  # no titles
    cur = _rep([QueryRow(query_id="q1", content_type="email",
                         seed_source_ids=["new-uuid-1"], seed_source_titles=["acme.md"])])
    result = regression_gate(cur, baseline, min_jaccard=0.8)
    assert result.passed is False
    assert "predates the seed-title format" in " ".join(result.violations)
    assert "--save-baseline" in " ".join(result.violations)


def test_regression_gate_stable_across_reingest_via_titles():
    # The seed-title fix: a re-ingest mints new Source UUIDs, but the corpus filenames (titles) are stable.
    # Baseline rows carry seed_source_titles; the current run retrieves the SAME titles (new UUIDs) →
    # Jaccard 1.0 → PASS (the old UUID-based gate would have scored 0.0 and falsely failed).
    baseline = {"rows": [{"id": "q1", "seed_source_titles": ["acme.md", "vendor.md"],
                          "seed_source_ids": ["OLD-uuid-a", "OLD-uuid-b"]}]}
    cur = _rep([QueryRow(query_id="q1", content_type="email",
                         seed_source_ids=["NEW-uuid-x", "NEW-uuid-y"],
                         seed_source_titles=["acme.md", "vendor.md"])])
    result = regression_gate(cur, baseline, min_jaccard=0.8)
    assert result.passed is True
    assert result.violations == []


def test_correctness_gate_skips_when_current_metric_nan():
    # Baseline has a real seed_recall@k; the current run produces an all-NaN seed_recall (e.g. a
    # no-gold/answer-only set), so its aggregate seed_recall@k is NaN — nothing to compare, so the
    # gate must SKIP it (can't compare ≠ regression), not falsely fail.
    baseline = {"aggregate": {"seed_recall@k": 0.9}}
    cur = _rep([QueryRow(query_id="q1", content_type="email")])  # seed_recall left math.nan
    assert math.isnan(cur.aggregate()["seed_recall@k"])          # precondition: current is NaN
    assert correctness_gate(cur, baseline).passed is True


def test_correctness_gate_passes_on_improvement():
    # Current strictly improves on the baseline → no violation, gate passes.
    baseline = {"aggregate": {"seed_recall@k": 0.5}}
    cur = _rep([QueryRow(query_id="q1", content_type="email", seed_recall=0.95)])
    result = correctness_gate(cur, baseline)
    assert result.passed is True
    assert result.violations == []


def test_correctness_gate_slice_threshold_fails_low_spec_slice():
    from stoa.eval.run import RunReport, QueryRow
    from stoa.eval.baseline import correctness_gate
    # spec slice all_recall = 0.5, below the 0.70 floor → fail
    a = QueryRow(query_id="s1", content_type="spec", context_recall=1.0); a.all_recall = 1.0
    b = QueryRow(query_id="s2", content_type="spec", context_recall=0.0); b.all_recall = 0.0
    rep = RunReport(rows=[a, b])
    rep.by_content_type = {"spec": [a, b]}
    g = correctness_gate(rep, {"aggregate": {}}, tolerance=0.05,
                         slice_thresholds={("content_type", "spec", "all_recall@k"): 0.70})
    assert g.passed is False
    assert any("spec" in v for v in g.violations)


def test_correctness_gate_multi_hop_slice_floor_fails():
    from stoa.eval.run import RunReport, QueryRow
    from stoa.eval.baseline import correctness_gate
    # multi-hop slice context_recall = 0.5, below the 0.70 floor → fail (the by_multi_hop branch)
    a = QueryRow(query_id="mh1", content_type="spec", context_recall=1.0); a.multi_hop = True
    b = QueryRow(query_id="mh2", content_type="spec", context_recall=0.0); b.multi_hop = True
    rep = RunReport(rows=[a, b])
    rep.by_multi_hop = {"multi_hop": [a, b]}
    g = correctness_gate(rep, {"aggregate": {}}, tolerance=0.05,
                         slice_thresholds={("multi_hop", "multi_hop", "context_recall@k"): 0.70})
    assert g.passed is False
    assert any("multi_hop" in v for v in g.violations)


def test_judge_floor_gate_fails_below_floor():
    from stoa.eval.run import RunReport, QueryRow
    from stoa.eval.baseline import judge_floor_gate
    # faithfulness mean 0.6 (< 0.80 floor) → FAIL; a hallucination/omission spike is real breakage.
    a = QueryRow(query_id="q1", content_type="spec"); a.faithfulness = 0.6; a.coverage = 1.0
    rep = RunReport(rows=[a])
    g = judge_floor_gate(rep, floor=0.80)
    assert g.passed is False
    assert any("faithfulness" in v for v in g.violations)


def test_judge_floor_gate_passes_above_floor():
    from stoa.eval.run import RunReport, QueryRow
    from stoa.eval.baseline import judge_floor_gate
    # 0.94 is above the 0.80 floor → PASS (a fine-grained wobble must not fail the gate).
    a = QueryRow(query_id="q1", content_type="spec"); a.faithfulness = 0.94; a.coverage = 0.96
    rep = RunReport(rows=[a])
    g = judge_floor_gate(rep, floor=0.80)
    assert g.passed is True
    assert g.violations == []


def test_judge_floor_gate_skips_unmeasured_judge():
    # No judge ran → faithfulness/coverage aggregate is NaN → not gated (can't fail on absent data).
    from stoa.eval.run import RunReport, QueryRow
    from stoa.eval.baseline import judge_floor_gate
    import math
    a = QueryRow(query_id="q1", content_type="spec")   # faithfulness/coverage left NaN
    rep = RunReport(rows=[a])
    assert math.isnan(rep.aggregate()["faithfulness"])   # precondition
    g = judge_floor_gate(rep, floor=0.80)
    assert g.passed is True


def test_correctness_gate_fails_on_decline_rate_regression():
    # A null query that confabulates instead of declining drops decline_rate below baseline →
    # must FAIL (hard gate: no silent failures). Previously decline_rate wasn't gated.
    from stoa.eval.run import RunReport, QueryRow
    from stoa.eval.baseline import correctness_gate
    base_row = QueryRow(query_id="null-1", content_type="spec"); base_row.declined_correctly = 1.0
    base = _rep([base_row]);
    import tempfile, os
    from stoa.eval.baseline import save_baseline, load_baseline
    fd, path = tempfile.mkstemp(suffix=".json"); os.close(fd)
    save_baseline(base, path)
    # current run: the null query confabulated → declined_correctly 0.0 → decline_rate 0.0
    cur_row = QueryRow(query_id="null-1", content_type="spec"); cur_row.declined_correctly = 0.0
    cur = _rep([cur_row])
    result = correctness_gate(cur, load_baseline(path), tolerance=0.05)
    os.unlink(path)
    assert result.passed is False
    assert any("decline_rate" in v for v in result.violations)
