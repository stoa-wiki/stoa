/**
 * The stoa palette catalog — the SINGLE SOURCE OF TRUTH for the design-system tokens.
 *
 * Every value here is the exact hex from the design's stylesheet
 * (the design source of truth, per the token-map contract). `index.css` must carry the `oklch()` conversion of
 * each of these — `palette.test.ts` proves it, so the CSS can never silently drift from
 * the design or hand-invent a value.
 *
 * Two theme records: `dark` (the design's default) + `light` (the "Paper" theme).
 * Keys are the design's token names; the shadcn semantic home for each is documented in
 * `frontend/DESIGN-SYSTEM.md` (the token map) and applied in `index.css`.
 */

export type PaletteKey =
  // surfaces
  | "bg"
  | "bg-tint"
  | "surface"
  | "surface-2"
  | "surface-hover"
  | "elevated"
  // ink (text)
  | "ink"
  | "ink-soft"
  | "ink-mute"
  | "ink-faint"
  // lines / borders
  | "line"
  | "line-strong"
  | "line-input"
  // accent (terracotta — the primary/CTA)
  | "accent"
  | "accent-hover"
  | "accent-press"
  | "accent-soft"
  | "accent-ink"
  // accent-2 (verdigris — the scarce brand secondary)
  | "accent-2"
  | "accent-2-hover"
  | "accent-2-soft"
  | "accent-2-ink"
  // semantic
  | "ok"
  | "ok-soft"
  | "warn"
  | "warn-soft"
  | "danger"
  | "danger-soft"
  | "info"
  // affordances
  | "ring"
  | "edge-hi"
  // entity-type palette (org/project read from accent/accent-2; these three are their own)
  | "type-person"
  | "type-concept"
  | "type-event";

export type Palette = Record<PaletteKey, string>;

/** Dark theme (design default) — warm near-black "paper & ink". */
export const dark: Palette = {
  bg: "#100d06",
  "bg-tint": "#16130b",
  surface: "#211d14",
  "surface-2": "#29241a",
  "surface-hover": "#302a1e",
  elevated: "#2c2719",

  ink: "#f4efe6",
  "ink-soft": "#d3c8b4",
  "ink-mute": "#a99e86",
  "ink-faint": "#857c66",

  line: "#5a4f3447",
  "line-strong": "#6d603f70",
  "line-input": "#6a5d3c",

  accent: "#c25c34",
  "accent-hover": "#d16e46",
  "accent-press": "#a94c28",
  "accent-soft": "#c25c3422",
  "accent-ink": "#150d07",

  "accent-2": "#6a9488",
  "accent-2-hover": "#7ba699",
  "accent-2-soft": "#6a948822",
  "accent-2-ink": "#0b1310",

  ok: "#7fb069",
  "ok-soft": "#7fb0691f",
  warn: "#e0a35e",
  "warn-soft": "#e0a35e1c",
  danger: "#e06c5e",
  "danger-soft": "#e06c5e1c",
  info: "#6ba3c4",

  ring: "#c25c3466",
  "edge-hi": "#ffffff0f",

  "type-person": "#c99a4e",
  "type-concept": "#b184b0",
  "type-event": "#7fa86a",
};

/** Light "Paper" theme — cream surfaces, ink text, AA-tuned accents on cream. */
export const light: Palette = {
  bg: "#f6f3ec",
  "bg-tint": "#f2eee4",
  surface: "#fdfcf9",
  "surface-2": "#f7f4ec",
  "surface-hover": "#efeadd",
  elevated: "#ffffff",

  ink: "#29230f",
  "ink-soft": "#47402f",
  "ink-mute": "#6a6150",
  "ink-faint": "#8c8168",

  line: "#d3cab6",
  "line-strong": "#c1b7a0",
  "line-input": "#b8ad93",

  accent: "#a8461f",
  "accent-hover": "#923a17",
  "accent-press": "#7e3213",
  "accent-soft": "#a8461f16",
  "accent-ink": "#ffffff",

  "accent-2": "#3f7a6b",
  "accent-2-hover": "#356a5c",
  "accent-2-soft": "#3f7a6b16",
  "accent-2-ink": "#ffffff",

  ok: "#4f8a3f",
  "ok-soft": "#4f8a3f16",
  warn: "#b5772a",
  "warn-soft": "#b5772a16",
  danger: "#c0503f",
  "danger-soft": "#c0503f14",
  info: "#3d7fa0",

  ring: "#b0512e55",
  "edge-hi": "#ffffffcc",

  "type-person": "#a4772f",
  "type-concept": "#8f5f8e",
  "type-event": "#5c7f48",
};

export const palettes = { dark, light } as const;
export type ThemeName = keyof typeof palettes;
