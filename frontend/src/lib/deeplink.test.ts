import { describe, it, expect } from "vitest";
import { conceptRoute, passageOrdinalFromHash, sourceRoute } from "./deeplink";

describe("conceptRoute", () => {
  it("builds the wiki concept path", () => {
    expect(conceptRoute("b1", "n9")).toBe("/brains/b1/wiki/concepts/n9");
  });
});

// The `#passage-{n}` fragment is emitted by sourceRoute and consumed by SourceView's deep-link
// scroll. Parsing it lives here alongside sourceRoute so the fragment convention has ONE home.
describe("passageOrdinalFromHash", () => {
  it("parses the ordinal out of a #passage-{n} fragment", () => {
    expect(passageOrdinalFromHash("#passage-0")).toBe(0);
    expect(passageOrdinalFromHash("#passage-12")).toBe(12);
  });

  it("tolerates a leading '#' being absent (the raw fragment)", () => {
    expect(passageOrdinalFromHash("passage-3")).toBe(3);
  });

  it("round-trips the fragment sourceRoute produces", () => {
    const route = sourceRoute("b1", "s1", 4); // → /brains/b1/sources/s1#passage-4
    const hash = route.slice(route.indexOf("#"));
    expect(passageOrdinalFromHash(hash)).toBe(4);
  });

  it("returns null for an absent / non-passage / malformed hash", () => {
    expect(passageOrdinalFromHash("")).toBeNull();
    expect(passageOrdinalFromHash(null)).toBeNull();
    expect(passageOrdinalFromHash(undefined)).toBeNull();
    expect(passageOrdinalFromHash("#section-2")).toBeNull();
    expect(passageOrdinalFromHash("#passage-")).toBeNull();
    expect(passageOrdinalFromHash("#passage-abc")).toBeNull();
  });
});
