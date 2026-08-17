import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { hexToOklch } from "./colorMath";
import { fidelityTokens, tokenMap } from "./tokenMap";

/**
 * The fidelity + presence guard on index.css.
 *
 * Reads the real stylesheet and, block by block (`:root` = light "Paper", `.dark` =
 * dark), asserts:
 *   1. every design-system token in the map is DEFINED in both blocks (presence), and
 *   2. each design-origin token carries EXACTLY hexToOklch(<the design hex>)
 *      (fidelity — no hand-invented values, the TRANSLATION.md discipline mechanised).
 *
 * If someone edits index.css by eye and drifts a value, this fails with the exact var.
 */

// Resolve relative to this test file's dir (src/theme) → ../index.css. Vitest runs
// with cwd = the frontend package root, so a package-relative path is also stable.
const cssPath = path.resolve(process.cwd(), "src/index.css");
const css = readFileSync(cssPath, "utf8");

/**
 * Extract the body of a top-level `selector { ... }` rule. Anchors the selector to the
 * start of a line so it can't match the same text inside a comment or an at-rule (e.g.
 * `.dark` appears in `@custom-variant dark (&:is(.dark *))` and `:root` in a comment).
 */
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

/** Read a custom property's value from a block body (top level of that block). */
function readVar(body: string, cssVar: string): string | null {
  // e.g. `  --primary: oklch(0.593 0.1417 41.03);`
  const re = new RegExp(`(?:^|[;{\\s])${cssVar.replace(/[-/\\^$*+?.()|[\]{}]/g, "\\$&")}\\s*:\\s*([^;]+);`);
  const m = body.match(re);
  return m ? m[1].trim() : null;
}

const rootBody = block(":root");
const darkBody = block(".dark");

describe("index.css — token presence (both themes)", () => {
  it.each(tokenMap.map((t) => [t.cssVar] as const))(
    "%s is defined in :root (light Paper)",
    (cssVar) => {
      expect(readVar(rootBody, cssVar), `${cssVar} missing from :root`).not.toBeNull();
    },
  );

  it.each(tokenMap.map((t) => [t.cssVar] as const))(
    "%s is defined in .dark",
    (cssVar) => {
      expect(readVar(darkBody, cssVar), `${cssVar} missing from .dark`).not.toBeNull();
    },
  );

  it("radius scale is defined", () => {
    for (const v of ["--radius", "--radius-pill"]) {
      expect(readVar(rootBody, v) ?? css.includes(v), `${v} present`).toBeTruthy();
    }
  });
});

describe("index.css — fidelity (values match the prototype hex, converted to oklch)", () => {
  it.each(fidelityTokens.map((t) => [t.cssVar, t.darkHex] as const))(
    ".dark %s === oklch(%s)",
    (cssVar, hex) => {
      expect(readVar(darkBody, cssVar)).toBe(hexToOklch(hex));
    },
  );

  it.each(fidelityTokens.map((t) => [t.cssVar, t.lightHex] as const))(
    ":root (Paper) %s === oklch(%s)",
    (cssVar, hex) => {
      expect(readVar(rootBody, cssVar)).toBe(hexToOklch(hex));
    },
  );
});

describe("index.css — the fidelity rule holds (no brand color on neutral shadcn vars)", () => {
  it("--accent (shadcn neutral hover) is NOT the terracotta primary", () => {
    // Terracotta primary and the neutral --accent hover fill must be different values.
    expect(readVar(darkBody, "--accent")).not.toBe(readVar(darkBody, "--primary"));
    expect(readVar(rootBody, "--accent")).not.toBe(readVar(rootBody, "--primary"));
  });
  it("verdigris lives on --secondary-brand, not shadcn's neutral --secondary", () => {
    expect(readVar(darkBody, "--secondary-brand")).not.toBe(readVar(darkBody, "--secondary"));
  });
});

describe("index.css — brain OWNED-vs-SHARED color language", () => {
  // The brain-ownership vocabulary: an OWNED brain rests on the terracotta identity
  // ("yours"); a SHARED-WITH-ME brain reads as verdigris (collaboration/knowledge —
  // the same hue family as --loc-remote / --secondary-brand). Presence (both themes) +
  // fidelity are already covered by the generic tokenMap blocks above; here we lock the
  // two RELATIONSHIPS that carry unique meaning — the shared/owned hues MUST equal the
  // location hues they borrow, or the "shared === managed's verdigris" language drifts.
  it("--brain-shared reads as verdigris (matches --loc-remote / --secondary-brand)", () => {
    // The collaboration hue: shared brains speak the same verdigris as the managed
    // location badge and the scarce brand secondary.
    expect(readVar(rootBody, "--brain-shared")).toBe(readVar(rootBody, "--loc-remote"));
    expect(readVar(darkBody, "--brain-shared")).toBe(readVar(darkBody, "--loc-remote"));
  });

  it("--brain-owned rests on the terracotta identity (matches --loc-local)", () => {
    expect(readVar(rootBody, "--brain-owned")).toBe(readVar(rootBody, "--loc-local"));
    expect(readVar(darkBody, "--brain-owned")).toBe(readVar(darkBody, "--loc-local"));
  });
});
