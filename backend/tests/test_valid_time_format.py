"""Answer-level temporal context (follows Feature C): the PURE, presentation-only interval FORMATTER.

`format_interval(valid_from, valid_to, valid_precision)` turns the stored bitemporal-lite columns into a
deterministic, locale-free human string the synthesis prompt can show (so an answer can contrast an
open/ongoing "since 2022" value against a closed/historical "2018–2022" one). Precision-aware (year is
the default granularity; month/day/datetime refine); None when there is no interval at all (→ the
graph-claim string stays byte-identical to today)."""
from datetime import datetime, timezone

from stoa.ingest.valid_time import format_interval

EN_DASH = "–"


def _utc(y, m=1, d=1, h=0, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=timezone.utc)


# ── none: no interval at all → None (the byte-identical guard's source of truth) ──────────────────────
def test_both_none_returns_none():
    assert format_interval(None, None, None) is None
    assert format_interval(None, None, "year") is None  # a stray precision hint alone is still no interval


# ── open / "since": from set, to None ─────────────────────────────────────────────────────────────────
def test_open_year():
    assert format_interval(_utc(2022), None, "year") == "since 2022"


def test_open_month_uses_fixed_english_abbrev_not_locale():
    assert format_interval(_utc(2022, 3, 1), None, "month") == "since Mar 2022"


def test_open_day_is_iso():
    assert format_interval(_utc(2022, 3, 1), None, "day") == "since 2022-03-01"


def test_open_datetime_shows_date_and_time():
    assert format_interval(_utc(2022, 3, 1, 10, 30), None, "datetime") == "since 2022-03-01 10:30"


def test_open_missing_precision_defaults_to_year():
    # A start with no precision hint degrades to the coarse (year) form, never crashes.
    assert format_interval(_utc(2022), None, None) == "since 2022"


# ── closed / range: both set → en-dash join (U+2013, deterministic/snapshot-safe) ─────────────────────
def test_closed_year_uses_en_dash():
    out = format_interval(_utc(2018), _utc(2022), "year")
    assert out == f"2018{EN_DASH}2022"
    assert "-" not in out  # specifically the EN-DASH, not an ASCII hyphen


def test_closed_month():
    assert format_interval(_utc(2018, 3, 1), _utc(2022, 6, 1), "month") == f"Mar 2018{EN_DASH}Jun 2022"


def test_closed_day():
    out = format_interval(_utc(2018, 3, 1), _utc(2022, 6, 15), "day")
    assert out == f"2018-03-01{EN_DASH}2022-06-15"


# ── until: from None, to set ──────────────────────────────────────────────────────────────────────────
def test_until_year():
    assert format_interval(None, _utc(2022), "year") == "until 2022"


def test_until_month():
    assert format_interval(None, _utc(2022, 6, 1), "month") == "until Jun 2022"


# ── every month abbreviation is the fixed English table (no locale dependency) ────────────────────────
def test_all_month_abbreviations_are_stable():
    expected = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    for i, abbr in enumerate(expected, start=1):
        assert format_interval(_utc(2022, i, 1), None, "month") == f"since {abbr} 2022"
