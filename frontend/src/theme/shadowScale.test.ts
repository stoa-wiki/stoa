import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { hexToOklch } from "./colorMath";

/**
 * Shadow-scale + scrim guard on index.css.
 *
 * The color TOKENS have a fidelity guard (tokens.test.ts) but the warm-black SHADOW and
 * SCRIM values were un-guarded, so the port had quietly softened the dark shadow alphas a
 * few % (losing the lit-material depth) and left the overlay a pure-black wash. This test
 * pins every shadow layer + the scrim to the design's EXACT alpha (styles.css), so a
 * future edit can't drift them by eye.
 *
 * Design source (styles.css):
 *   dark  67-70:  sm #0007/#0005 · md #000c/#0008 · lg/pop #000e/#000a
 *   light 120-123: sm #0000001a/#00000012 · md #0000002e/#00000014 ·
 *                  lg #00000033/#0000001a · pop #00000038/#0000001f
 *   scrim 349/353: dark #0009 · light #3a2f1c40
 */
const cssPath = path.resolve(process.cwd(), "src/index.css");
const css = readFileSync(cssPath, "utf8");

function block(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const re = new RegExp(`^${escaped}\\s*(?:,[^{]*)?\\{`, "m");
  const m = re.exec(css);
  expect(m, `rule "${selector} {" present`).not.toBeNull();
  const open = css.indexOf("{", m!.index);
  let depth = 0;
  for (let i = open; i < css.length; i++) {
    if (css[i] === "{") depth++;
    else if (css[i] === "}") {
      depth--;
      if (depth === 0) return css.slice(open + 1, i);
    }
  }
  throw new Error(`unbalanced block for ${selector}`);
}

function readVar(body: string, cssVar: string): string | null {
  const re = new RegExp(
    `(?:^|[;{\\s])${cssVar.replace(/[-/\\^$*+?.()|[\]{}]/g, "\\$&")}\\s*:\\s*([^;]+);`,
  );
  const m = body.match(re);
  return m ? m[1].trim() : null;
}

const rootBody = block(":root"); // light "Paper"
const darkBody = block(".dark");

/** The alpha of each shadow LAYER, as the design hex → its oklch alpha string. */
const alpha = (hex: string) => {
  const m = hexToOklch(hex).match(/\/\s*([\d.]+%)\)/);
  if (!m) throw new Error(`no alpha in ${hex}`);
  return m[1];
};

// [cssVar, dark layer hexes, light layer hexes] — order = the two layers in the value.
const SHADOWS: [string, string[], string[]][] = [
  ["--shadow-sm", ["#0007", "#0005"], ["#0000001a", "#00000012"]],
  ["--shadow-md", ["#000c", "#0008"], ["#0000002e", "#00000014"]],
  ["--shadow-lg", ["#000e", "#000a"], ["#00000033", "#0000001a"]],
  ["--shadow-pop", ["#000e", "#000a"], ["#00000038", "#0000001f"]],
];

describe("index.css — shadow scale matches the prototype's exact alphas", () => {
  it.each(SHADOWS)("%s (dark) carries the prototype layer alphas", (cssVar, darkHexes) => {
    const value = readVar(darkBody, cssVar);
    expect(value, `${cssVar} present in .dark`).not.toBeNull();
    for (const hex of darkHexes) {
      expect(value, `${cssVar} dark contains alpha ${alpha(hex)} (from ${hex})`).toContain(
        `/ ${alpha(hex)})`,
      );
    }
  });

  it.each(SHADOWS)("%s (light Paper) carries the prototype layer alphas", (cssVar, _d, lightHexes) => {
    const value = readVar(rootBody, cssVar);
    expect(value, `${cssVar} present in :root`).not.toBeNull();
    for (const hex of lightHexes) {
      expect(value, `${cssVar} light contains alpha ${alpha(hex)} (from ${hex})`).toContain(
        `/ ${alpha(hex)})`,
      );
    }
  });
});

describe("index.css — overlay scrim is the prototype's themed value (not pure black)", () => {
  it("dark scrim === prototype #0009", () => {
    expect(readVar(darkBody, "--scrim")).toBe(hexToOklch("#0009"));
  });
  it("light scrim === prototype #3a2f1c40 (a warm ink, not black)", () => {
    expect(readVar(rootBody, "--scrim")).toBe(hexToOklch("#3a2f1c40"));
  });
});
