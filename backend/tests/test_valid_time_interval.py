"""Bitemporal-lite: the PURE valid-time interval logic (no DB, no LLM).

Covers the research's interval failure modes: explicit-only parsing + relative-date rejection (the O2
fabrication guard's second line), precision expansion (year → full-year span), half-open Allen collapse
to DISJOINT vs OVERLAP, boundary/adjacency, and the CONTRADICTS decision table (coexist / truncate /
supersede / same-window-conflict / undated-degradation). Zero domain-specific code — the same functions
decide every use case (office-holder / employment / residence / product-version / pricing / membership)."""
from datetime import datetime, timezone

import pytest

from stoa.ingest.valid_time import (
    parse_temporal, resolve_validity, span, decide, TemporalDecision,
)


def _utc(y, m=1, d=1, h=0, mi=0, s=0):
    return datetime(y, m, d, h, mi, s, tzinfo=timezone.utc)


# ── parse_temporal: explicit-only, granularity-detecting, NEVER infer ────────────────────────────────
def test_parse_year_floors_to_jan1_and_marks_year_precision():
    dt, prec = parse_temporal("2020")
    assert dt == _utc(2020) and prec == "year"


def test_parse_month_floors_to_first_of_month():
    dt, prec = parse_temporal("2020-06")
    assert dt == _utc(2020, 6, 1) and prec == "month"


def test_parse_day():
    dt, prec = parse_temporal("2020-06-15")
    assert dt == _utc(2020, 6, 15) and prec == "day"


def test_parse_full_datetime_with_offset_is_tz_aware():
    dt, prec = parse_temporal("2020-06-15T10:30:00+00:00")
    assert prec == "datetime" and dt == _utc(2020, 6, 15, 10, 30, 0)
    assert dt.tzinfo is not None  # never naive → no naive/aware comparison crash later


def test_parse_z_suffix_datetime():
    dt, prec = parse_temporal("2021-01-01T00:00:00Z")
    assert prec == "datetime" and dt == _utc(2021, 1, 1)


@pytest.mark.parametrize("vague", ["recently", "last year", "in Q1", "Q1 2020", "June 2020",
                                   "sometime in 2020", "", "   ", None, "the 90s", "2020ish"])
def test_relative_or_vague_dates_are_rejected_never_inferred(vague):
    # The O2 fabrication guard's deterministic second line: a non-ISO / relative / vague string is NOT
    # coerced into a date — it returns (None, None) so the claim stays UNDATED (never a fabricated date).
    assert parse_temporal(vague) == (None, None)


# ── resolve_validity: claim-level (from, to, precision), end-granularity drives expansion ─────────────
def test_resolve_open_ended_since_date():
    vf, vt, prec = resolve_validity("2020", None, None)
    assert vf == _utc(2020) and vt is None and prec == "year"


def test_resolve_bounded_range():
    vf, vt, prec = resolve_validity("2018", "2022", None)
    assert vf == _utc(2018) and vt == _utc(2022) and prec == "year"


def test_resolve_all_none_is_fully_undated():
    assert resolve_validity(None, None, None) == (None, None, None)


def test_resolve_rejects_vague_and_stays_undated():
    assert resolve_validity("recently", "later", "year") == (None, None, None)


# ── span: half-open [start, end_exclusive); precision expands the END unit ────────────────────────────
def test_span_year_expands_end_to_start_of_next_year():
    start, end = span(_utc(2018), _utc(2022), "year")
    assert start == _utc(2018) and end == _utc(2023)  # 2022 the YEAR is included → exclusive 2023-01-01


def test_span_month_expands_end_to_next_month():
    start, end = span(_utc(2020, 6, 1), _utc(2020, 6, 1), "month")
    assert start == _utc(2020, 6, 1) and end == _utc(2020, 7, 1)


def test_span_december_month_rolls_the_year():
    _, end = span(_utc(2020, 12, 1), _utc(2020, 12, 1), "month")
    assert end == _utc(2021, 1, 1)


def test_span_day_expands_end_by_one_day():
    _, end = span(_utc(2020, 6, 15), _utc(2020, 6, 15), "day")
    assert end == _utc(2020, 6, 16)


def test_span_datetime_end_is_exclusive_as_is():
    _, end = span(_utc(2020, 1, 1), _utc(2020, 6, 15, 10, 30), "datetime")
    assert end == _utc(2020, 6, 15, 10, 30)


def test_span_open_end_stays_none():
    _, end = span(_utc(2020), None, "year")
    assert end is None


# ── decide: the CONTRADICTS consequence decision table ────────────────────────────────────────────────
# Each triple is (valid_from, valid_to, precision). `decide(new, existing)`.
def test_disjoint_both_bounded_coexist():
    # office-holder handover: Bob 2018-2021, Alice 2022-2025 → half-open adjacency at year precision
    # (Bob=[2018,2022), Alice=[2022,2026)) → DISJOINT → coexist. (A SHARED boundary year, e.g.
    # 2018-2022 vs 2022-2026, would overlap within 2022 at year granularity → honest conflict, not
    # coexistence — "can't prove disjointness at this precision ⇒ don't rescue".)
    d = decide((_utc(2022), _utc(2025), "year"), (_utc(2018), _utc(2021), "year"))
    assert d.action == "coexist" and d.conflict is False


def test_open_ended_earlier_plus_later_start_truncates_existing():
    # E "CEO since 2018" (open), N "CEO since 2022" (open) → coexist + truncate E.valid_to = 2022.
    new = (_utc(2022), None, "year")
    existing = (_utc(2018), None, "year")
    d = decide(new, existing)
    assert d.action == "truncate"
    assert d.truncate_target == "existing"
    assert d.truncate_to == _utc(2022)  # later.start


def test_open_ended_earlier_is_the_new_claim_truncates_new():
    # Symmetry: if the NEW claim is the earlier open-ended one, IT is the one truncated (not E).
    new = (_utc(2010), None, "year")
    existing = (_utc(2015), None, "year")
    d = decide(new, existing)
    assert d.action == "truncate" and d.truncate_target == "new" and d.truncate_to == _utc(2015)


def test_same_window_overlap_is_supersede_conflict():
    # Both dated, same start-year → genuine same-window conflict → supersede + flag.
    d = decide((_utc(2020), None, "year"), (_utc(2020), None, "year"))
    assert d.action == "supersede" and d.conflict is True


def test_bounded_overlap_different_starts_is_conflict():
    # Overlapping bounded windows (not mere adjacency) → genuine conflict → supersede + flag.
    d = decide((_utc(2020), _utc(2025), "year"), (_utc(2018), _utc(2023), "year"))
    assert d.action == "supersede" and d.conflict is True


def test_either_side_undated_supersedes_plainly():
    # N dated, E undated → cannot prove disjointness → supersede (today's behavior), NOT a flagged conflict.
    d = decide((_utc(2022), None, "year"), (None, None, None))
    assert d.action == "supersede" and d.conflict is False
    d2 = decide((None, None, None), (_utc(2022), None, "year"))
    assert d2.action == "supersede" and d2.conflict is False


def test_fully_undated_both_sides_supersedes_plainly():
    # The vast-majority case (graceful degradation): both undated → plain supersede.
    d = decide((None, None, None), (None, None, None))
    assert d.action == "supersede" and d.conflict is False


def test_precision_year_overlaps_month_within_that_year():
    # Precision expansion: "in 2020" (year) OVERLAPS "in June 2020" (month) → same-window conflict.
    d = decide((_utc(2020), _utc(2020), "year"), (_utc(2020, 6, 1), _utc(2020, 6, 1), "month"))
    assert d.action == "supersede" and d.conflict is True


def test_half_open_adjacency_is_disjoint():
    # [.., 2020-01-01) vs [2020-01-01, ..) share only the exclusive boundary → DISJOINT → coexist.
    new = (_utc(2020, 1, 1), None, "datetime")
    existing = (_utc(2018, 1, 1), _utc(2020, 1, 1), "datetime")
    d = decide(new, existing)
    assert d.action == "coexist"


def test_disjoint_events_at_different_times_coexist():
    # Immutable point-events (residence spells) at different, non-overlapping times → coexist.
    d = decide((_utc(2021, 3, 1), _utc(2021, 3, 1), "day"),
               (_utc(2019, 5, 1), _utc(2019, 5, 1), "day"))
    assert d.action == "coexist"
