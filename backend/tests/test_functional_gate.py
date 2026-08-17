"""Gate-LOGIC tests for the functional exit gate (pure, no DB): the per-capability bar-application
functions map a measured-metrics dict -> the existing GateResult, and render_functional_gate renders the
per-feature PASS/FAIL readout. These are TDD'd first (the datasets + measurement drivers are exercised
by the integrity tests + the DB-backed gate run)."""
from __future__ import annotations

from stoa.eval.baseline import GateResult
from stoa.eval import functional as S


# ── F canonicalization ────────────────────────────────────────────────────────────────────────────
def test_f_gate_passes_on_perfect_metrics():
    m = {"overmerge_count": 0, "automerge_precision": 1.0, "cross_domain_parity": True,
         "twins_folded": 11, "twins_total": 11}
    g = S.f_gate(m)
    assert isinstance(g, GateResult)
    assert g.passed is True
    assert g.violations == []


def test_f_gate_fails_on_a_single_overmerge():
    m = {"overmerge_count": 1, "automerge_precision": 1.0, "cross_domain_parity": True,
         "twins_folded": 11, "twins_total": 11}
    g = S.f_gate(m)
    assert g.passed is False
    assert any("over-merge" in v.lower() for v in g.violations)


def test_f_gate_fails_when_automerge_precision_below_one():
    m = {"overmerge_count": 0, "automerge_precision": 0.97, "cross_domain_parity": True,
         "twins_folded": 11, "twins_total": 11}
    g = S.f_gate(m)
    assert g.passed is False
    assert any("precision" in v.lower() for v in g.violations)


def test_f_gate_fails_when_cross_domain_parity_broken():
    m = {"overmerge_count": 0, "automerge_precision": 1.0, "cross_domain_parity": False,
         "twins_folded": 11, "twins_total": 11}
    g = S.f_gate(m)
    assert g.passed is False
    assert any("parity" in v.lower() for v in g.violations)


# ── G2 contradiction pre-filter parity ──────────────────────────────────────────────────────────────
def test_g2_gate_passes_when_no_contradiction_lost():
    m = {"contradictions_off": 10, "contradictions_on": 10, "contradictions_lost": 0,
         "calls_off": 30, "calls_on": 14, "call_reduction": 0.533, "false_flags": 0}
    g = S.g2_gate(m)
    assert g.passed is True


def test_g2_gate_fails_when_a_contradiction_is_lost():
    m = {"contradictions_off": 10, "contradictions_on": 9, "contradictions_lost": 1,
         "calls_off": 30, "calls_on": 14, "call_reduction": 0.533, "false_flags": 0}
    g = S.g2_gate(m)
    assert g.passed is False
    assert any("lost" in v.lower() for v in g.violations)


def test_g2_gate_fails_on_a_false_flag():
    m = {"contradictions_off": 10, "contradictions_on": 10, "contradictions_lost": 0,
         "calls_off": 30, "calls_on": 14, "call_reduction": 0.533, "false_flags": 1}
    g = S.g2_gate(m)
    assert g.passed is False


def test_g2_call_reduction_is_soft_reported_not_gated():
    # Below the 40% soft bar must NOT fail the hard gate (it's reported, not gated).
    m = {"contradictions_off": 10, "contradictions_on": 10, "contradictions_lost": 0,
         "calls_off": 30, "calls_on": 25, "call_reduction": 0.166, "false_flags": 0}
    g = S.g2_gate(m)
    assert g.passed is True


# ── B1 tamper seal ──────────────────────────────────────────────────────────────────────────────────
def test_b1_gate_passes_on_full_detection_no_false_alarm():
    m = {"detection_rate": 1.0, "false_alarm_rate": 0.0, "must_fail_total": 4,
         "must_fail_detected": 4, "must_clean_total": 3, "must_clean_false_alarms": 0,
         "reason_mismatches": 0}
    g = S.b1_gate(m)
    assert g.passed is True


def test_b1_gate_fails_on_a_missed_tamper():
    m = {"detection_rate": 0.75, "false_alarm_rate": 0.0, "must_fail_total": 4,
         "must_fail_detected": 3, "must_clean_total": 3, "must_clean_false_alarms": 0,
         "reason_mismatches": 0}
    g = S.b1_gate(m)
    assert g.passed is False


def test_b1_gate_fails_on_a_false_alarm():
    m = {"detection_rate": 1.0, "false_alarm_rate": 0.34, "must_fail_total": 4,
         "must_fail_detected": 4, "must_clean_total": 3, "must_clean_false_alarms": 1,
         "reason_mismatches": 0}
    g = S.b1_gate(m)
    assert g.passed is False


def test_b1_gate_fails_on_a_wrong_reason():
    m = {"detection_rate": 1.0, "false_alarm_rate": 0.0, "must_fail_total": 4,
         "must_fail_detected": 4, "must_clean_total": 3, "must_clean_false_alarms": 0,
         "reason_mismatches": 1}
    g = S.b1_gate(m)
    assert g.passed is False


# ── A faithfulness (deterministic locate half) ───────────────────────────────────────────────────────
def test_a_gate_passes_at_bars():
    m = {"span_accuracy": 1.0, "hallucination_catch": 1.0, "false_flag_rate": 0.0,
         "n_provenance": 13, "n_fabrication": 13, "n_honest": 18}
    g = S.a_gate(m)
    assert g.passed is True


def test_a_gate_fails_when_span_accuracy_below_bar():
    m = {"span_accuracy": 0.80, "hallucination_catch": 1.0, "false_flag_rate": 0.0,
         "n_provenance": 13, "n_fabrication": 13, "n_honest": 18}
    g = S.a_gate(m)
    assert g.passed is False


def test_a_gate_fails_when_hallucination_catch_below_bar():
    m = {"span_accuracy": 1.0, "hallucination_catch": 0.80, "false_flag_rate": 0.0,
         "n_provenance": 13, "n_fabrication": 13, "n_honest": 18}
    g = S.a_gate(m)
    assert g.passed is False


def test_a_gate_fails_when_false_flag_above_bar():
    m = {"span_accuracy": 1.0, "hallucination_catch": 1.0, "false_flag_rate": 0.10,
         "n_provenance": 13, "n_fabrication": 13, "n_honest": 18}
    g = S.a_gate(m)
    assert g.passed is False


# ── C valid-time ─────────────────────────────────────────────────────────────────────────────────────
def test_c_gate_passes_at_bars():
    m = {"decision_accuracy": 1.0, "min_per_type_accuracy": 1.0, "degrade_parity": 1.0,
         "fabricated_dates": 0, "explicit_parse_failures": 0, "per_type": {}}
    g = S.c_gate(m)
    assert g.passed is True


def test_c_gate_fails_when_a_per_type_accuracy_below_bar():
    m = {"decision_accuracy": 0.95, "min_per_type_accuracy": 0.80, "degrade_parity": 1.0,
         "fabricated_dates": 0, "explicit_parse_failures": 0, "per_type": {"pricing": 0.80}}
    g = S.c_gate(m)
    assert g.passed is False


def test_c_gate_fails_when_degrade_parity_broken():
    m = {"decision_accuracy": 1.0, "min_per_type_accuracy": 1.0, "degrade_parity": 0.8,
         "fabricated_dates": 0, "explicit_parse_failures": 0, "per_type": {}}
    g = S.c_gate(m)
    assert g.passed is False


def test_c_gate_fails_on_a_fabricated_date():
    m = {"decision_accuracy": 1.0, "min_per_type_accuracy": 1.0, "degrade_parity": 1.0,
         "fabricated_dates": 1, "explicit_parse_failures": 0, "per_type": {}}
    g = S.c_gate(m)
    assert g.passed is False


# ── report rendering + exit contract ─────────────────────────────────────────────────────────────────
def test_render_functional_gate_shows_each_feature_and_verdict():
    results = [
        S.FunctionalGateResult("F", "F canonicalization", S.f_gate(
            {"overmerge_count": 0, "automerge_precision": 1.0, "cross_domain_parity": True,
             "twins_folded": 11, "twins_total": 11}),
            {"overmerge_count": 0, "automerge_precision": 1.0}),
        S.FunctionalGateResult("B1", "B1 tamper seal", S.b1_gate(
            {"detection_rate": 0.75, "false_alarm_rate": 0.0, "must_fail_total": 4,
             "must_fail_detected": 3, "must_clean_total": 3, "must_clean_false_alarms": 0,
             "reason_mismatches": 0}),
            {"detection_rate": 0.75}),
    ]
    out = S.render_functional_gate(results)
    assert "F canonicalization" in out
    assert "B1 tamper seal" in out
    assert "PASS" in out and "FAIL" in out


def test_all_passed_helper():
    good = [S.FunctionalGateResult("F", "F", GateResult(passed=True), {})]
    bad = [S.FunctionalGateResult("F", "F", GateResult(passed=False, violations=["x"]), {})]
    assert S.all_passed(good) is True
    assert S.all_passed(bad) is False


def test_render_is_exported_from_report_module():
    # The spec pins render_functional_gate in report.py; functional re-exports the same object.
    from stoa.eval.report import render_functional_gate as from_report
    assert S.render_functional_gate is from_report


def test_cli_functional_bars_alias_the_source_of_truth_no_drift():
    # The _FUNCTIONAL_* bars pinned in cli.py MUST equal functional's source-of-truth constants.
    import stoa.cli as cli
    assert cli._FUNCTIONAL_F_OVERMERGE_MAX == S.F_OVERMERGE_MAX
    assert cli._FUNCTIONAL_F_AUTOMERGE_PRECISION_MIN == S.F_AUTOMERGE_PRECISION_MIN
    assert cli._FUNCTIONAL_G2_CONTRADICTIONS_LOST_MAX == S.G2_CONTRADICTIONS_LOST_MAX
    assert cli._FUNCTIONAL_B1_DETECTION_MIN == S.B1_DETECTION_MIN
    assert cli._FUNCTIONAL_B1_FALSE_ALARM_MAX == S.B1_FALSE_ALARM_MAX
    assert cli._FUNCTIONAL_A_SPAN_ACCURACY_MIN == S.A_SPAN_ACCURACY_MIN
    assert cli._FUNCTIONAL_A_HALLUCINATION_CATCH_MIN == S.A_HALLUCINATION_CATCH_MIN
    assert cli._FUNCTIONAL_A_FALSE_FLAG_MAX == S.A_FALSE_FLAG_MAX
    assert cli._FUNCTIONAL_C_PER_TYPE_ACCURACY_MIN == S.C_PER_TYPE_ACCURACY_MIN
    assert cli._FUNCTIONAL_C_DEGRADE_PARITY_MIN == S.C_DEGRADE_PARITY_MIN
    assert cli._FUNCTIONAL_C_FABRICATED_DATES_MAX == S.C_FABRICATED_DATES_MAX
