import { describe, expect, it } from "vitest";
import { contrastRatio, hexToOklch, parseHex, relativeLuminance } from "./colorMath";

describe("parseHex", () => {
  it("parses #rrggbb", () => {
    expect(parseHex("#c25c34")).toEqual({ r: 194, g: 92, b: 52, a: 1 });
  });
  it("parses #rrggbbaa alpha", () => {
    const { a } = parseHex("#c25c3466");
    expect(a).toBeCloseTo(0x66 / 255, 4);
  });
  it("expands #rgb shorthand", () => {
    expect(parseHex("#fff")).toEqual({ r: 255, g: 255, b: 255, a: 1 });
  });
  it("expands #rgba shorthand", () => {
    const p = parseHex("#0008");
    expect(p).toMatchObject({ r: 0, g: 0, b: 0 });
    expect(p.a).toBeCloseTo(0x88 / 255, 4);
  });
  it("tolerates a leading # or not", () => {
    expect(parseHex("c25c34")).toEqual(parseHex("#c25c34"));
  });
  it("throws on garbage", () => {
    expect(() => parseHex("#zzz")).toThrow();
    expect(() => parseHex("#12")).toThrow();
  });
});

describe("hexToOklch — reference anchors (CSS Color 4 / OKLab)", () => {
  // Anchors verified against the CSS Color 4 reference conversion.
  it("white → lightness 1, zero chroma", () => {
    expect(hexToOklch("#ffffff")).toBe("oklch(1 0 0)");
  });
  it("black → lightness 0, zero chroma", () => {
    expect(hexToOklch("#000000")).toBe("oklch(0 0 0)");
  });
  it("mid grey collapses to achromatic", () => {
    const s = hexToOklch("#808080");
    expect(s).toMatch(/^oklch\(0\.[0-9]+ 0 0\)$/);
  });
  it("terracotta accent lands in the warm-orange hue band (~41°)", () => {
    const s = hexToOklch("#c25c34");
    expect(s).toBe("oklch(0.593 0.1417 41.03)");
  });
  it("verdigris secondary lands in the teal hue band (~175°)", () => {
    const s = hexToOklch("#6a9488");
    expect(s).toBe("oklch(0.6321 0.0495 175.03)");
  });
  it("emits an alpha suffix for translucent inputs", () => {
    expect(hexToOklch("#c25c3466")).toBe("oklch(0.593 0.1417 41.03 / 40%)");
    expect(hexToOklch("#ffffff0f")).toBe("oklch(1 0 0 / 5.9%)");
  });
  it("is deterministic (same input → same string)", () => {
    expect(hexToOklch("#a8461f")).toBe(hexToOklch("#a8461f"));
  });
});

describe("relativeLuminance", () => {
  it("white = 1, black = 0", () => {
    expect(relativeLuminance("#ffffff")).toBeCloseTo(1, 5);
    expect(relativeLuminance("#000000")).toBeCloseTo(0, 5);
  });
});

describe("contrastRatio (WCAG 2.1)", () => {
  it("black on white = 21:1", () => {
    expect(contrastRatio("#000000", "#ffffff")).toBeCloseTo(21, 1);
  });
  it("is symmetric", () => {
    expect(contrastRatio("#c25c34", "#100d06")).toBeCloseTo(
      contrastRatio("#100d06", "#c25c34"),
      6,
    );
  });
  it("identical colors = 1:1", () => {
    expect(contrastRatio("#211d14", "#211d14")).toBeCloseTo(1, 6);
  });
});
