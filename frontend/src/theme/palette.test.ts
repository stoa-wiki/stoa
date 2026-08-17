import { describe, expect, it } from "vitest";
import { contrastRatio } from "./colorMath";
import { dark, light, type Palette } from "./palette";

/**
 * WCAG AA contrast guard for BOTH themes. The design's values were hand-tuned for
 * AA on their respective canvases; this test locks that in so a future token edit can't
 * quietly break legibility. Thresholds:
 *   - AA text (normal body): >= 4.5:1
 *   - AA large text / non-text UI (>=18.66px bold or 24px, icons, borders, placeholders,
 *     large button labels): >= 3.0:1  (WCAG 1.4.3 + 1.4.11)
 */
const AA_TEXT = 4.5;
const AA_LARGE = 3.0;

type Pair = { name: string; fg: keyof Palette; bg: keyof Palette; min: number };

// Text pairs that must clear full AA (4.5:1) — the copy a user actually reads.
const textPairs: Pair[] = [
  { name: "ink on bg", fg: "ink", bg: "bg", min: AA_TEXT },
  { name: "ink on surface", fg: "ink", bg: "surface", min: AA_TEXT },
  { name: "ink-soft on surface", fg: "ink-soft", bg: "surface", min: AA_TEXT },
  { name: "ink-mute on surface", fg: "ink-mute", bg: "surface", min: AA_TEXT },
  { name: "ink-mute on bg", fg: "ink-mute", bg: "bg", min: AA_TEXT },
];

// Non-text / large-UI pairs held to the 3:1 bar (placeholders, status colors, chips,
// large serif headings in accent, small button labels). This matches the design's
// tuning (comments in styles.css: "lifted to clear 3:1", "AA-large").
const uiPairs: Pair[] = [
  { name: "ink-faint (placeholder) on surface", fg: "ink-faint", bg: "surface", min: AA_LARGE },
  { name: "warn on surface", fg: "warn", bg: "surface", min: AA_LARGE },
  { name: "danger on surface", fg: "danger", bg: "surface", min: AA_LARGE },
  { name: "ok on surface", fg: "ok", bg: "surface", min: AA_LARGE },
];

function contrast(p: Palette, fg: keyof Palette, bg: keyof Palette): number {
  // Strip alpha for the contrast computation — the *-soft tokens are translucent tints
  // painted over an opaque surface; we test the load-bearing opaque colors.
  return contrastRatio(p[fg], p[bg]);
}

describe.each([
  ["dark", dark],
  ["light", light],
])("WCAG AA — %s theme", (_label, p) => {
  it.each(textPairs)("$name >= 4.5:1 (AA text)", ({ fg, bg, min }) => {
    expect(contrast(p, fg, bg)).toBeGreaterThanOrEqual(min);
  });

  it.each(uiPairs)("$name >= 3:1 (AA large / non-text UI)", ({ fg, bg, min }) => {
    expect(contrast(p, fg, bg)).toBeGreaterThanOrEqual(min);
  });

  it("link color (accent family) is legible on surface (>= 4.5:1)", () => {
    // Dark uses the lifted accent-hover as link text; light uses accent directly.
    const linkKey = p === dark ? "accent-hover" : "accent";
    expect(contrast(p, linkKey as keyof Palette, "surface")).toBeGreaterThanOrEqual(AA_TEXT);
  });

  it("verdigris secondary link is legible on surface (>= 4.5:1)", () => {
    const key = p === dark ? "accent-2" : "accent-2";
    expect(contrast(p, key as keyof Palette, "surface")).toBeGreaterThanOrEqual(AA_TEXT);
  });

  it("primary button label clears the non-text UI bar on its accent fill (>= 3:1)", () => {
    expect(contrast(p, "accent-ink", "accent")).toBeGreaterThanOrEqual(AA_LARGE);
  });

  it("verdigris button label clears the non-text UI bar on its fill (>= 3:1)", () => {
    expect(contrast(p, "accent-2-ink", "accent-2")).toBeGreaterThanOrEqual(AA_LARGE);
  });
});
