import { describe, it, expect } from "vitest";
import { formatValidInterval } from "./validtime";

// Bitemporal-lite valid-time: a claim's real-world validity interval, formatted per the stated precision
// for a slick, non-overwhelming chip. Pure function — UTC-based so a floored midnight-UTC boundary
// (e.g. "2019-01-01T00:00:00Z") never drifts a day/year in a behind-UTC timezone.
describe("formatValidInterval", () => {
  it("formats a closed year-precision interval as 'YYYY–YYYY' (en dash)", () => {
    expect(
      formatValidInterval("2018-01-01T00:00:00Z", "2022-01-01T00:00:00Z", "year"),
    ).toBe("2018–2022");
  });

  it("formats an open-ended year interval as 'since YYYY'", () => {
    expect(formatValidInterval("2019-01-01T00:00:00Z", null, "year")).toBe("since 2019");
  });

  it("formats a month-precision endpoint as 'Mon YYYY'", () => {
    expect(formatValidInterval("2020-06-01T00:00:00Z", null, "month")).toBe("since Jun 2020");
  });

  it("formats a closed month interval as 'Mon YYYY–Mon YYYY'", () => {
    expect(
      formatValidInterval("2020-06-01T00:00:00Z", "2021-03-01T00:00:00Z", "month"),
    ).toBe("Jun 2020–Mar 2021");
  });

  it("formats a day/datetime-precision endpoint as 'Mon D, YYYY'", () => {
    expect(formatValidInterval("2020-06-12T00:00:00Z", null, "day")).toBe("since Jun 12, 2020");
  });

  it("formats an open-start interval as 'until <endpoint>'", () => {
    expect(formatValidInterval(null, "2022-01-01T00:00:00Z", "year")).toBe("until 2022");
  });

  it("collapses a single-unit interval (from == to) to one endpoint", () => {
    expect(
      formatValidInterval("2019-01-01T00:00:00Z", "2019-01-01T00:00:00Z", "year"),
    ).toBe("2019");
  });

  it("returns null when there is no real-world date (the undated majority)", () => {
    expect(formatValidInterval(null, null, null)).toBeNull();
    expect(formatValidInterval(undefined, undefined, undefined)).toBeNull();
  });

  it("does not drift the year across a timezone (floored midnight-UTC boundary)", () => {
    // "2019-01-01T00:00:00Z" is Dec 31 2018 in any behind-UTC zone under local getters — must stay 2019.
    expect(formatValidInterval("2019-01-01T00:00:00Z", null, "year")).toBe("since 2019");
  });

  it("returns null for an unparseable date string (never crashes)", () => {
    expect(formatValidInterval("not-a-date", null, "year")).toBeNull();
  });

  it("falls back to the year when precision is unknown/absent", () => {
    expect(formatValidInterval("2021-05-04T00:00:00Z", null, null)).toBe("since 2021");
  });
});
