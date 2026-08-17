"""Bitemporal-lite (valid-time): the PURE, use-case-agnostic interval logic that
refines the CONSEQUENCE of the LLM's existing `CONTRADICTS` verdict. No DB, no LLM, no domain
schema, no reasoner — just deterministic date parsing + half-open interval comparison, so the SAME code
decides every use case (office-holder / employment / residence / product-version / pricing / membership).

Design decisions (locked; verified against the decision table):

  * EXPLICIT-ONLY parsing (the fabrication guard's deterministic second line). `parse_temporal`
    accepts ONLY unambiguous ISO-8601 date/datetime forms (YYYY, YYYY-MM, YYYY-MM-DD, or a full ISO
    datetime). A relative/vague string ("recently", "last year", "Q1 2020", "June 2020") returns
    (None, None): a mis-extracted date is worse than none, so we NEVER infer one. The extraction prompt
    is the first guard; this is the second, so even a disobedient model can't fabricate a stored date.

  * PRECISION drives END expansion, not the start. A start is a floor (the beginning of its unit), so a
    year/month/day/datetime start all pin the same lower bound once floored. The END is expanded to the
    EXCLUSIVE start of the NEXT unit ("in 2020" = [2020-01-01, 2021-01-01)) so a coarse-grained end
    includes its whole unit — this is what makes "2020 (year) OVERLAPS June-2020 (month)" come out true.

  * "DATED" means a claim has a valid_from (a start). A NULL valid_to is meaningful (open/ongoing), so
    it does NOT make a claim undated — it is the Row-3 "open-ended" case. Only a MISSING start makes a
    claim undated → we can't place it on the timeline → supersede (today's behavior). Fully-NULL claims
    (the vast majority) are undated on both sides → plain supersede → BYTE-IDENTICAL to today.

  * Truncation sets the earlier open-ended claim's valid_to to the later's start as an EXACT boundary
    (precision "datetime") so re-expansion can't re-introduce the overlap it was meant to remove.

All datetimes are tz-aware UTC, so a naive/aware comparison can never crash the reconcile path."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

_YEAR_RE = re.compile(r"^\d{4}$")
_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_temporal(raw: str | None) -> tuple[datetime | None, str | None]:
    """Parse ONE explicit date string → (floored tz-aware UTC datetime, precision) or (None, None).

    EXPLICIT-ONLY: only ISO-8601 year / year-month / year-month-day / full datetime are accepted. Any
    other string (relative, vague, prose, malformed) → (None, None) — never inferred, never guessed."""
    if not raw or not isinstance(raw, str):
        return None, None
    s = raw.strip()
    if not s:
        return None, None
    try:
        if _YEAR_RE.match(s):
            return datetime(int(s), 1, 1, tzinfo=timezone.utc), "year"
        if _MONTH_RE.match(s):
            y, m = (int(x) for x in s.split("-"))
            return datetime(y, m, 1, tzinfo=timezone.utc), "month"
        if _DAY_RE.match(s):
            y, m, d = (int(x) for x in s.split("-"))
            return datetime(y, m, d, tzinfo=timezone.utc), "day"
        # A full ISO datetime (tolerate a trailing 'Z' which older fromisoformat versions reject).
        iso = s[:-1] + "+00:00" if s.endswith("Z") else s
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt, "datetime"
    except (ValueError, TypeError):
        return None, None


# Fixed English month abbreviations — a hard-coded table (NOT strftime %b, which is locale-dependent) so
# the formatted interval is byte-deterministic run-to-run on any host (snapshot-safe for eval).
_MONTH_ABBR = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
               "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _fmt_point(dt: datetime, precision: str | None) -> str:
    """One endpoint → a deterministic, locale-free string at the given granularity. Year is the default
    (None/unknown precision degrades to the coarse year form — never crashes)."""
    if precision == "month":
        return f"{_MONTH_ABBR[dt.month - 1]} {dt.year}"
    if precision == "day":
        return f"{dt.year:04d}-{dt.month:02d}-{dt.day:02d}"
    if precision == "datetime":
        return f"{dt.year:04d}-{dt.month:02d}-{dt.day:02d} {dt.hour:02d}:{dt.minute:02d}"
    return str(dt.year)  # "year" (default / None / unknown)


def format_interval(valid_from: datetime | None, valid_to: datetime | None,
                    valid_precision: str | None) -> str | None:
    """Presentation-only: turn the stored (valid_from, valid_to, valid_precision) into a human interval
    string for the ANSWER context, or None when there is no interval (both bounds None → no annotation →
    the graph-claim string stays byte-identical to today). Precision-aware, deterministic, no locale deps:

      * open   (from set, to None) → "since 2022" / "since Mar 2022" / "since 2022-03-01" per precision.
      * closed (both set)          → "2018–2022" (EN-DASH U+2013), month/day/datetime per precision.
      * until  (from None, to set) → "until 2022".

    Pure formatting — no DB, no LLM, no parsing (the bounds are already resolved datetimes)."""
    if valid_from is None and valid_to is None:
        return None
    if valid_to is None:                       # open / ongoing
        return f"since {_fmt_point(valid_from, valid_precision)}"
    if valid_from is None:                      # bounded-above only
        return f"until {_fmt_point(valid_to, valid_precision)}"
    # closed range — EN-DASH (U+2013), no surrounding spaces.
    return f"{_fmt_point(valid_from, valid_precision)}–{_fmt_point(valid_to, valid_precision)}"


def resolve_validity(valid_from: str | None, valid_to: str | None,
                     precision_hint: str | None = None) -> tuple[datetime | None, datetime | None, str | None]:
    """Claim-level resolve: parse the extractor's raw from/to strings into stored (valid_from, valid_to,
    valid_precision). Explicit-only (a vague endpoint parses to None). The stored precision is DERIVED
    from the ACTUAL parsed granularity of the date strings (the END drives interval expansion, else the
    start) — the LLM's `precision_hint` is accepted but deliberately NOT trusted for the interval math:
    the string's own granularity is authoritative, so a model that says "2020" with precision "day"
    still expands as a full year (a wrong hint can't mis-scale the interval). All-None in → all-None out
    (the fully-undated majority)."""
    vf, vf_prec = parse_temporal(valid_from)
    vt, vt_prec = parse_temporal(valid_to)
    if vf is None and vt is None:
        return None, None, None
    # A parsed date always carries a granularity, so this is never None here; the string wins over the hint.
    precision = vt_prec or vf_prec
    return vf, vt, precision


def _add_unit(dt: datetime, precision: str | None) -> datetime:
    """The EXCLUSIVE end of the unit that `dt` begins, for the given precision."""
    if precision == "year":
        return dt.replace(year=dt.year + 1)
    if precision == "month":
        return dt.replace(year=dt.year + 1, month=1) if dt.month == 12 else dt.replace(month=dt.month + 1)
    if precision == "day":
        return dt + timedelta(days=1)
    return dt  # datetime (or unknown): the instant is used as-is (already exclusive/point)


def span(valid_from: datetime | None, valid_to: datetime | None,
         precision: str | None) -> tuple[datetime | None, datetime | None]:
    """The half-open [start, end_exclusive) span. start = valid_from (None ⇒ open/undated start);
    end = the exclusive end of valid_to's unit (None ⇒ open/ongoing end)."""
    end = None if valid_to is None else _add_unit(valid_to, precision)
    return valid_from, end


def _overlaps(a_start: datetime, a_end: datetime | None,
              b_start: datetime, b_end: datetime | None) -> bool:
    """Do half-open [a_start, a_end) and [b_start, b_end) overlap? end None ⇒ +infinity. Adjacency
    (a_end == b_start) is DISJOINT (half-open). Both starts are concrete (callers gate on that)."""
    a_before_b = a_end is not None and a_end <= b_start
    b_before_a = b_end is not None and b_end <= a_start
    return not (a_before_b or b_before_a)


@dataclass
class TemporalDecision:
    """The refined consequence of a `CONTRADICTS` verdict.
      * action "coexist"   — both claims stay active (disjoint real-world validity: THE WIN).
      * action "truncate"  — both stay active; the earlier open-ended claim's valid_to is closed to the
                             later's start (`truncate_target` names which claim, `truncate_to` the value).
      * action "supersede" — the existing claim is retired (today's behavior). `conflict` True marks a
                             genuine SAME-WINDOW contradiction (flag for review); False is the plain
                             "can't prove disjointness" / undated degradation supersede."""
    action: str                                  # "coexist" | "truncate" | "supersede"
    conflict: bool = False                       # True ⇒ genuine same-window conflict (flag for review)
    truncate_target: str | None = None           # "new" | "existing" (only for action == "truncate")
    truncate_to: datetime | None = None          # the closing boundary (only for action == "truncate")


def decide(new: tuple[datetime | None, datetime | None, str | None],
           existing: tuple[datetime | None, datetime | None, str | None]) -> TemporalDecision:
    """Given a NEW claim N and an EXISTING active claim E that the LLM verdict already deemed to
    CONTRADICT, decide the consequence per the decision table. Pure comparison — no reasoner."""
    n_from, n_to, n_prec = new
    e_from, e_to, e_prec = existing

    # Either side undated (no start) — including the fully-NULL majority → can't prove disjointness →
    # supersede (today's behavior, BYTE-IDENTICAL). Not a flagged same-window conflict.
    if n_from is None or e_from is None:
        return TemporalDecision(action="supersede", conflict=False)

    n_start, n_end = span(n_from, n_to, n_prec)
    e_start, e_end = span(e_from, e_to, e_prec)

    if not _overlaps(n_start, n_end, e_start, e_end):
        return TemporalDecision(action="coexist")

    # They overlap. A shared start is a genuine same-window conflict.
    if n_start == e_start:
        return TemporalDecision(action="supersede", conflict=True)

    # Different starts + overlap. If the EARLIER-starting claim is open-ended, its open end simply hadn't
    # been closed yet — close it to the later's start so the two become adjacent (disjoint) and coexist.
    if e_start < n_start:
        earlier, later, target, later_start = existing, new, "existing", n_start
    else:
        earlier, later, target, later_start = new, existing, "new", e_start
    earlier_end = span(earlier[0], earlier[1], earlier[2])[1]
    if earlier_end is None:
        return TemporalDecision(action="truncate", truncate_target=target, truncate_to=later_start)

    # Earlier is bounded yet still overlaps the later → genuinely conflicting windows → supersede + flag.
    return TemporalDecision(action="supersede", conflict=True)
