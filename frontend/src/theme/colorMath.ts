/**
 * Color math for the design-system token layer.
 *
 * Two jobs, both pure + deterministic so they can guard the tokens in tests:
 *  1. `hexToOklch` — convert an sRGB hex (the design source of truth in
 *     the design's stylesheet) into the exact
 *     `oklch()` string written into `index.css`. This lets a test assert the CSS was
 *     ported faithfully (no hand-invented values) — the token-map discipline,
 *     mechanised.
 *  2. `contrastRatio` — the WCAG 2.1 relative-luminance contrast ratio between two
 *     colors, so a test can prove both themes clear AA on the key text/bg/accent pairs.
 *
 * Conversion follows CSS Color 4 / Björn Ottosson's OKLab reference. It is intentionally
 * dependency-free (no color lib) — the numbers are the contract.
 */

export type Rgba = { r: number; g: number; b: number; a: number };

/** Parse #rgb / #rgba / #rrggbb / #rrggbbaa into 0–255 channels + 0–1 alpha. */
export function parseHex(hex: string): Rgba {
  let h = hex.trim().replace(/^#/, "");
  let a = 1;
  if (h.length === 4) {
    // #rgba
    a = parseInt(h[3] + h[3], 16) / 255;
    h = h.slice(0, 3);
  }
  if (h.length === 3) {
    h = h
      .split("")
      .map((c) => c + c)
      .join("");
  }
  if (h.length === 8) {
    a = parseInt(h.slice(6, 8), 16) / 255;
    h = h.slice(0, 6);
  }
  if (h.length !== 6 || /[^0-9a-fA-F]/.test(h)) {
    throw new Error(`Invalid hex color: "${hex}"`);
  }
  return {
    r: parseInt(h.slice(0, 2), 16),
    g: parseInt(h.slice(2, 4), 16),
    b: parseInt(h.slice(4, 6), 16),
    a,
  };
}

/** sRGB channel (0–255) → linear-light (0–1). */
function srgbToLinear(c: number): number {
  const x = c / 255;
  return x <= 0.04045 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4);
}

const round = (x: number, n: number): number => {
  const f = Math.pow(10, n);
  return Math.round(x * f) / f;
};

/**
 * Convert an sRGB hex to a CSS `oklch()` string. Alpha (if < 1) is emitted as
 * ` / NN%`. Achromatic colors (near-zero chroma) collapse hue+chroma to `0 0` so
 * the output is stable (no meaningless hue on greys/white/black).
 */
export function hexToOklch(hex: string): string {
  const { r, g, b, a } = parseHex(hex);
  const lr = srgbToLinear(r);
  const lg = srgbToLinear(g);
  const lb = srgbToLinear(b);

  const l = 0.4122214708 * lr + 0.5363325363 * lg + 0.0514459929 * lb;
  const m = 0.2119034982 * lr + 0.6806995451 * lg + 0.1073969566 * lb;
  const s = 0.0883024619 * lr + 0.2817188376 * lg + 0.6299787005 * lb;

  const l_ = Math.cbrt(l);
  const m_ = Math.cbrt(m);
  const s_ = Math.cbrt(s);

  const L = 0.2104542553 * l_ + 0.793617785 * m_ - 0.0040720468 * s_;
  const A = 1.9779984951 * l_ - 2.428592205 * m_ + 0.4505937099 * s_;
  const B = 0.0259040371 * l_ + 0.7827717662 * m_ - 0.808675766 * s_;

  const C = Math.sqrt(A * A + B * B);
  let h = (Math.atan2(B, A) * 180) / Math.PI;
  if (h < 0) h += 360;

  const Lr = round(L, 4);
  const alphaSuffix = a < 1 ? ` / ${round(a * 100, 1)}%` : "";

  // Treat very low chroma as achromatic for a stable, readable value.
  if (C < 0.0005) {
    return `oklch(${Lr} 0 0${alphaSuffix})`;
  }
  return `oklch(${Lr} ${round(C, 4)} ${round(h, 2)}${alphaSuffix})`;
}

/** WCAG relative luminance of an sRGB hex (ignores alpha). */
export function relativeLuminance(hex: string): number {
  const { r, g, b } = parseHex(hex);
  return 0.2126 * srgbToLinear(r) + 0.7152 * srgbToLinear(g) + 0.0722 * srgbToLinear(b);
}

/** WCAG 2.1 contrast ratio (1–21) between two opaque sRGB hex colors. */
export function contrastRatio(hexA: string, hexB: string): number {
  const la = relativeLuminance(hexA);
  const lb = relativeLuminance(hexB);
  const hi = Math.max(la, lb);
  const lo = Math.min(la, lb);
  return (hi + 0.05) / (lo + 0.05);
}
