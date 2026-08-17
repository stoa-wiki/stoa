/**
 * The token map — design token → shadcn/stoa CSS variable, for BOTH themes.
 *
 * This is the machine-readable form of the TRANSLATION.md contract, and the single
 * source of truth behind three things that must never drift:
 *   - `index.css` (the actual `oklch()` values written into `:root` + `.dark`),
 *   - `tokens.test.ts` (asserts index.css carries the faithful conversion of each hex),
 *   - `frontend/DESIGN-SYSTEM.md` (the written companion; keep its table in sync).
 *
 * THE FIDELITY RULE: terracotta `--accent` (design) → shadcn **`--primary`**;
 * verdigris `--accent-2` → a NEW **`--secondary-brand`** family. shadcn's own `--accent`
 * / `--secondary` stay NEUTRAL hover/button fills — never overloaded with brand color.
 */

import { dark, light, type PaletteKey } from "./palette";

export interface TokenEntry {
  /** The CSS custom property written into index.css (`:root` + `.dark`). */
  cssVar: string;
  /** Design token name (source of truth), or a short note for derived/literal tokens. */
  proto: string;
  /** Human-readable role — powers the DESIGN-SYSTEM.md table + Storybook Foundations. */
  role: string;
  /** Dark-theme hex (design value, or a literal for derived tokens). */
  darkHex: string;
  /** Light-theme ("Paper") hex. */
  lightHex: string;
  /**
   * true = this token claims a design origin, so tokens.test.ts asserts index.css
   * carries EXACTLY hexToOklch(hex). false = a genuinely-new derived token (foreground
   * on a fill, etc.) — still present-checked, but documented as derived, not "invented".
   */
  fidelity: boolean;
}

const p = (key: PaletteKey): { darkHex: string; lightHex: string } => ({
  darkHex: dark[key],
  lightHex: light[key],
});

/**
 * Core shadcn semantic vars (already consumed by the 24 ui/ primitives) remapped onto
 * the warm-antiquity palette. Order mirrors index.css for easy cross-reading.
 */
export const tokenMap: TokenEntry[] = [
  // ---- Surfaces ----
  { cssVar: "--background", proto: "--bg", role: "App canvas", ...p("bg"), fidelity: true },
  { cssVar: "--card", proto: "--surface", role: "Card / panel surface", ...p("surface"), fidelity: true },
  { cssVar: "--card-foreground", proto: "--ink", role: "Text on cards", ...p("ink"), fidelity: true },
  { cssVar: "--popover", proto: "--elevated", role: "Modals / menus / toasts", ...p("elevated"), fidelity: true },
  { cssVar: "--popover-foreground", proto: "--ink", role: "Text on popovers", ...p("ink"), fidelity: true },

  // ---- Text ----
  { cssVar: "--foreground", proto: "--ink", role: "Primary text", ...p("ink"), fidelity: true },
  { cssVar: "--muted-foreground", proto: "--ink-mute", role: "Metadata / tertiary text", ...p("ink-mute"), fidelity: true },

  // ---- Neutral fills (shadcn --secondary / --muted / --accent are NEUTRAL, not brand) ----
  { cssVar: "--secondary", proto: "--surface-2", role: "Neutral button / chip fill (shadcn secondary)", ...p("surface-2"), fidelity: true },
  { cssVar: "--secondary-foreground", proto: "--ink", role: "Text on neutral fill", ...p("ink"), fidelity: true },
  { cssVar: "--muted", proto: "--surface-2", role: "Muted background block", ...p("surface-2"), fidelity: true },
  { cssVar: "--accent", proto: "--surface-hover", role: "Neutral HOVER fill (shadcn accent — NOT terracotta)", ...p("surface-hover"), fidelity: true },
  { cssVar: "--accent-foreground", proto: "--ink", role: "Text on neutral hover fill", ...p("ink"), fidelity: true },

  // ---- Primary (terracotta — the CTA) ----
  { cssVar: "--primary", proto: "--accent (terracotta)", role: "Primary CTA / brand terracotta", ...p("accent"), fidelity: true },
  { cssVar: "--primary-foreground", proto: "--accent-ink", role: "Text on terracotta", ...p("accent-ink"), fidelity: true },

  // ---- Lines / inputs / focus ----
  { cssVar: "--border", proto: "--line", role: "Hairline borders", ...p("line"), fidelity: true },
  { cssVar: "--input", proto: "--line-input", role: "Input borders", ...p("line-input"), fidelity: true },
  { cssVar: "--ring", proto: "--ring", role: "Focus ring", ...p("ring"), fidelity: true },

  // ---- Semantic status ----
  { cssVar: "--destructive", proto: "--danger", role: "Destructive / error", ...p("danger"), fidelity: true },
  { cssVar: "--destructive-foreground", proto: "(derived: white on danger)", role: "Text on destructive fill", darkHex: "#ffffff", lightHex: "#ffffff", fidelity: false },
  { cssVar: "--success", proto: "--ok", role: "Success", ...p("ok"), fidelity: true },
  { cssVar: "--success-foreground", proto: "(derived: white on success)", role: "Text on success fill", darkHex: "#ffffff", lightHex: "#ffffff", fidelity: false },
  { cssVar: "--warn", proto: "--warn", role: "Warning (new — app previously lacked this)", ...p("warn"), fidelity: true },
  { cssVar: "--warn-foreground", proto: "(derived: ink on warn)", role: "Text on warn fill", darkHex: "#150d07", lightHex: "#ffffff", fidelity: false },
  { cssVar: "--info", proto: "--info", role: "Informational", ...p("info"), fidelity: true },

  // ---- Extended surface + ink steps (the design's fuller hierarchy) ----
  { cssVar: "--bg-tint", proto: "--bg-tint", role: "Faint canvas tint", ...p("bg-tint"), fidelity: true },
  { cssVar: "--surface-2", proto: "--surface-2", role: "Secondary fill step", ...p("surface-2"), fidelity: true },
  { cssVar: "--surface-hover", proto: "--surface-hover", role: "Hover fill step", ...p("surface-hover"), fidelity: true },
  { cssVar: "--elevated", proto: "--elevated", role: "Elevated surface (alias of popover)", ...p("elevated"), fidelity: true },
  { cssVar: "--ink-soft", proto: "--ink-soft", role: "Secondary text", ...p("ink-soft"), fidelity: true },
  { cssVar: "--ink-faint", proto: "--ink-faint", role: "Placeholders / hints (>=3:1)", ...p("ink-faint"), fidelity: true },
  { cssVar: "--line-strong", proto: "--line-strong", role: "Stronger hairline", ...p("line-strong"), fidelity: true },

  // ---- Primary extended (hover / press / soft tint) ----
  { cssVar: "--primary-hover", proto: "--accent-hover", role: "Terracotta hover", ...p("accent-hover"), fidelity: true },
  { cssVar: "--primary-press", proto: "--accent-press", role: "Terracotta pressed", ...p("accent-press"), fidelity: true },
  { cssVar: "--primary-soft", proto: "--accent-soft", role: "Low-alpha terracotta tint", ...p("accent-soft"), fidelity: true },

  // ---- Secondary BRAND (verdigris — the scarce antiquity differentiator; NEW family) ----
  { cssVar: "--secondary-brand", proto: "--accent-2 (verdigris)", role: "Scarce brand secondary — knowledge affordances, links, alt entity family", ...p("accent-2"), fidelity: true },
  { cssVar: "--secondary-brand-foreground", proto: "--accent-2-ink", role: "Text on verdigris", ...p("accent-2-ink"), fidelity: true },
  { cssVar: "--secondary-brand-hover", proto: "--accent-2-hover", role: "Verdigris hover", ...p("accent-2-hover"), fidelity: true },
  { cssVar: "--secondary-brand-soft", proto: "--accent-2-soft", role: "Low-alpha verdigris tint", ...p("accent-2-soft"), fidelity: true },

  // ---- Soft status tints ----
  { cssVar: "--success-soft", proto: "--ok-soft", role: "Success tint", ...p("ok-soft"), fidelity: true },
  { cssVar: "--warn-soft", proto: "--warn-soft", role: "Warn tint", ...p("warn-soft"), fidelity: true },
  { cssVar: "--destructive-soft", proto: "--danger-soft", role: "Destructive tint", ...p("danger-soft"), fidelity: true },

  // ---- Edge highlight (the lit-material top inner highlight on raised surfaces) ----
  { cssVar: "--edge-highlight", proto: "--edge-hi", role: "1px top inner highlight on cards/raised surfaces", ...p("edge-hi"), fidelity: true },

  // ---- Entity-type palette → chart slots (org/project lead; person/concept/event follow) ----
  { cssVar: "--chart-1", proto: "--type-org = --accent", role: "Entity: Organization (terracotta)", ...p("accent"), fidelity: true },
  { cssVar: "--chart-2", proto: "--type-project = --accent-2", role: "Entity: Project (verdigris)", ...p("accent-2"), fidelity: true },
  { cssVar: "--chart-3", proto: "--type-person", role: "Entity: Person (ochre)", ...p("type-person"), fidelity: true },
  { cssVar: "--chart-4", proto: "--type-concept", role: "Entity: Concept (plum)", ...p("type-concept"), fidelity: true },
  { cssVar: "--chart-5", proto: "--type-event", role: "Entity: Event (olive)", ...p("type-event"), fidelity: true },

  // ---- Location vocabulary (honest "where your data lives" badge) ----
  { cssVar: "--loc-local", proto: "--accent", role: "Local — on your machine (terracotta)", ...p("accent"), fidelity: true },
  { cssVar: "--loc-self", proto: "--ink-mute", role: "Self-hosted — your own cloud (neutral)", ...p("ink-mute"), fidelity: true },
  { cssVar: "--loc-remote", proto: "--accent-2", role: "Managed — we host it (verdigris)", ...p("accent-2"), fidelity: true },

  // ---- Brain ownership vocabulary (OWNED-vs-SHARED color language) ----
  // OWNED rests on the terracotta identity ("yours" — same as --loc-local); SHARED-WITH-ME
  // reads as the verdigris collaboration hue (same as --loc-remote / --secondary-brand).
  { cssVar: "--brain-owned", proto: "--accent", role: "Brain you own (terracotta identity — 'yours')", ...p("accent"), fidelity: true },
  { cssVar: "--brain-shared", proto: "--accent-2", role: "Brain shared with you (verdigris collaboration)", ...p("accent-2"), fidelity: true },
];

/** The subset whose value must match the deterministic hex→oklch conversion exactly. */
export const fidelityTokens = tokenMap.filter((t) => t.fidelity);
