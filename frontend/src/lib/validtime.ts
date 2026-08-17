/**
 * Bitemporal-lite: format a claim's REAL-WORLD validity interval into a small,
 * muted human chip — "2018–2022", "since 2019", "Jun 2020". The backend stores the interval exactly
 * as the source stated it (never inferred) and records the stated granularity in `valid_precision`;
 * this turns the raw fields into calm reader-facing text so time-scoped facts read as coexisting
 * over time, not as contradictions. No backend jargon (valid_from / valid_precision / "bitemporal")
 * ever reaches the reader — only the formatted string.
 *
 * UTC is authoritative. The backend floors each endpoint to the start of its unit in UTC
 * ("in 2019" → 2019-01-01T00:00:00Z), so we read the parts with the getUTC* accessors: a
 * local-time reader would show "2018" for that boundary in any behind-UTC timezone.
 */

const MONTHS = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
] as const;

/** Format ONE endpoint at the claim's stated precision (UTC parts). Returns null when unparseable. */
function formatPoint(iso: string, precision: string | null | undefined): string | null {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  const year = d.getUTCFullYear();
  const monthDay = `${MONTHS[d.getUTCMonth()]} ${d.getUTCDate()}, ${year}`;
  switch (precision) {
    case "month":
      return `${MONTHS[d.getUTCMonth()]} ${year}`;
    case "day":
    case "datetime":
      return monthDay;
    case "year":
    default:
      // Unknown/absent precision degrades to the coarsest, safest granularity (the year).
      return String(year);
  }
}

/**
 * Turn (valid_from, valid_to, valid_precision) into a display interval, or null when there is
 * nothing to show (the undated majority, or an unparseable value — never a crash, never a chip).
 *
 *   both endpoints  → "2018–2022" (en dash); collapses to one when they format identically ("2019")
 *   open end        → "since 2019"
 *   open start      → "until 2022"
 */
export function formatValidInterval(
  validFrom: string | null | undefined,
  validTo: string | null | undefined,
  precision: string | null | undefined,
): string | null {
  const from = validFrom ? formatPoint(validFrom, precision) : null;
  const to = validTo ? formatPoint(validTo, precision) : null;
  if (from && to) return from === to ? from : `${from}–${to}`;
  if (from) return `since ${from}`;
  if (to) return `until ${to}`;
  return null;
}
