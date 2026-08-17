# stoa design system

The **warm-antiquity "paper & ink"** design language the stoa app builds against. Captured
once, up front, in tokens the app imports — so nothing re-derives it.

This is the **written companion** to the living Storybook catalog. Run it with:

```bash
cd frontend
npm run storybook        # dev catalog at http://localhost:6006
npm run build-storybook  # static build → storybook-static/
```

Use the **theme toolbar** at the top of the Storybook canvas to flip **dark ⇄ light "Paper"** —
every story renders in both.

---

## 1. The identity

- **Terracotta** (`#c25c34` dark / `#a8461f` light) — the primary call-to-action. A warm, earthy
  fired-clay tone: calm and premium. Keep it *scarce* — one primary CTA per view.
- **Verdigris** (`#6a9488` / `#3f7a6b`) — the weathered-bronze patina on ancient bronze; stoa's
  **secondary brand**. Used *scarcely*: knowledge affordances, a second entity-type family, links,
  the graph's alternate node color. The antiquity differentiator.
- **Fraunces** — the display serif for headings, the greeting, the wordmark; the chosen identity.
  **Inter** for body, **JetBrains Mono** for code/keys.
- **Two first-class themes** — dark (default at boot) and a real light **"Paper"** theme (cream
  surfaces, ink text). Both are tuned for **WCAG AA**.

## 2. THE FIDELITY RULE (non-negotiable)

The source of truth is the code and the tests that guard it: `src/theme/palette.ts` (the hex
values), `src/theme/tokenMap.ts` (what maps where), and `src/index.css` (the `oklch()` output).

> **Never invent a token without a shadcn home and a `hex → oklch` conversion.**

Concretely, and enforced by tests:

- **Terracotta → shadcn `--primary`** (the CTA color).
- **Verdigris → a NEW `--secondary-brand` family** (shadcn has no home for it).
- **shadcn's own `--accent` / `--secondary` / `--muted` stay NEUTRAL** hover/button/block fills —
  they are **never** overloaded with brand color. (This is the single most common shadcn mistake;
  `src/theme/tokens.test.ts` fails if `--accent` ever equals `--primary`.)

Every value in `frontend/src/index.css` is the palette hex from `src/theme/palette.ts` converted to
`oklch()` by a deterministic function (`src/theme/colorMath.ts`, CSS Color 4 / OKLab). The single
source of truth for what maps where is `src/theme/tokenMap.ts` + `src/theme/palette.ts`. Two tests
guard it:

- **`src/theme/tokens.test.ts`** — reads `index.css` and asserts each token equals
  `hexToOklch(<the palette hex>)` in **both** `:root` (Paper) and `.dark`. No hand-edited drift.
- **`src/theme/palette.test.ts`** — proves **both themes clear WCAG AA** on the key text / bg /
  accent pairs.

### How to add a token (the discipline)

1. Add the hex to `src/theme/palette.ts` (both themes).
2. Give it a shadcn-style home + role in `src/theme/tokenMap.ts` (`fidelity: true` if it's a
   direct palette color; `false` for a genuinely-derived value like a foreground-on-fill).
3. Write the `oklch()` value into `src/index.css` (`:root` + `.dark`) and register it in
   `@theme inline` if components need a Tailwind utility for it.
4. `npm run test` — the fidelity + presence tests confirm you didn't drift or invent.

## 3. Themes & the runtime toggle

- **Tokens** live in `frontend/src/index.css`: `@theme inline` (Tailwind color/scale registration)
  + `:root` (the light "Paper" theme) + `.dark` (dark). The app boots `<html class="dark">`.
- **Toggle:** `src/theme/useTheme.tsx` — a `ThemeProvider` + `useTheme()` hook.
  - `theme` = the user's choice (`"dark" | "light" | "system"`); `resolvedTheme` = what's actually
    showing (system resolved to dark/light).
  - Toggles the **`.dark` class on `<html>`** (shadcn convention) and mirrors a **`data-theme`**
    attribute so CSS that keys off it keeps working.
  - **Persists** to `localStorage["stoa-theme"]`; **defaults to the OS preference**; follows the OS
    live while on `"system"`.
  - **Degrades gracefully** — a blocked/throwing `localStorage` never crashes; it falls back to the
    system preference.
  - **No flash-of-wrong-theme:** an inline pre-paint script in `index.html` sets the class before
    React mounts.
- **Surfaced** in the Topbar (`ThemeToggle`, sun/moon) and the ⌘K command palette ("Switch to
  Paper / dark").

## 4. Token map (design token → shadcn, hex ↔ oklch, both themes)

Generated from `src/theme/tokenMap.ts`; keep in sync (the tests will catch drift).

| shadcn var | Design token | Role | Dark (hex → oklch) | Light Paper (hex → oklch) |
|---|---|---|---|---|
| `--background` | `--bg` | App canvas | `#100d06` → `oklch(0.1602 0.0157 88.91)` | `#f6f3ec` → `oklch(0.9645 0.0098 87.47)` |
| `--card` | `--surface` | Card / panel surface | `#211d14` → `oklch(0.2323 0.0175 86.82)` | `#fdfcf9` → `oklch(0.991 0.0041 91.45)` |
| `--card-foreground` | `--ink` | Text on cards | `#f4efe6` → `oklch(0.9535 0.0131 82.4)` | `#29230f` → `oklch(0.2574 0.0343 93.13)` |
| `--popover` | `--elevated` | Modals / menus / toasts | `#2c2719` → `oklch(0.2739 0.0252 90.68)` | `#ffffff` → `oklch(1 0 0)` |
| `--popover-foreground` | `--ink` | Text on popovers | `#f4efe6` → `oklch(0.9535 0.0131 82.4)` | `#29230f` → `oklch(0.2574 0.0343 93.13)` |
| `--foreground` | `--ink` | Primary text | `#f4efe6` → `oklch(0.9535 0.0131 82.4)` | `#29230f` → `oklch(0.2574 0.0343 93.13)` |
| `--muted-foreground` | `--ink-mute` | Metadata / tertiary text | `#a99e86` → `oklch(0.7022 0.0361 86.3)` | `#6a6150` → `oklch(0.4961 0.0284 83.32)` |
| `--secondary` | `--surface-2` | Neutral button / chip fill (shadcn secondary) | `#29241a` → `oklch(0.2626 0.0192 84.45)` | `#f7f4ec` → `oklch(0.9673 0.0111 89.72)` |
| `--secondary-foreground` | `--ink` | Text on neutral fill | `#f4efe6` → `oklch(0.9535 0.0131 82.4)` | `#29230f` → `oklch(0.2574 0.0343 93.13)` |
| `--muted` | `--surface-2` | Muted background block | `#29241a` → `oklch(0.2626 0.0192 84.45)` | `#f7f4ec` → `oklch(0.9673 0.0111 89.72)` |
| `--accent` | `--surface-hover` | Neutral HOVER fill (shadcn accent — NOT terracotta) | `#302a1e` → `oklch(0.2878 0.0225 84.41)` | `#efeadd` → `oklch(0.9374 0.0181 89.36)` |
| `--accent-foreground` | `--ink` | Text on neutral hover fill | `#f4efe6` → `oklch(0.9535 0.0131 82.4)` | `#29230f` → `oklch(0.2574 0.0343 93.13)` |
| `--primary` | `--accent (terracotta)` | Primary CTA / brand terracotta | `#c25c34` → `oklch(0.593 0.1417 41.03)` | `#a8461f` → `oklch(0.5184 0.1391 40.44)` |
| `--primary-foreground` | `--accent-ink` | Text on terracotta | `#150d07` → `oklch(0.1678 0.0185 59.35)` | `#ffffff` → `oklch(1 0 0)` |
| `--border` | `--line` | Hairline borders | `#5a4f3447` → `oklch(0.4312 0.0436 88.3 / 27.8%)` | `#d3cab6` → `oklch(0.8409 0.0289 86.65)` |
| `--input` | `--line-input` | Input borders | `#6a5d3c` → `oklch(0.4824 0.0513 88.87)` | `#b8ad93` → `oklch(0.7499 0.0381 87.81)` |
| `--ring` | `--ring` | Focus ring | `#c25c3466` → `oklch(0.593 0.1417 41.03 / 40%)` | `#b0512e55` → `oklch(0.5487 0.1335 40.05 / 33.3%)` |
| `--destructive` | `--danger` | Destructive / error | `#e06c5e` → `oklch(0.6662 0.1476 28.66)` | `#c0503f` → `oklch(0.574 0.1477 30.82)` |
| `--destructive-foreground` | `(derived: white on danger)` | Text on destructive fill | `oklch(1 0 0)` *(derived)* | `oklch(1 0 0)` *(derived)* |
| `--success` | `--ok` | Success | `#7fb069` → `oklch(0.7049 0.1118 136.48)` | `#4f8a3f` → `oklch(0.575 0.1242 139.32)` |
| `--success-foreground` | `(derived: white on success)` | Text on success fill | `oklch(1 0 0)` *(derived)* | `oklch(1 0 0)` *(derived)* |
| `--warn` | `--warn` | Warning (new — app previously lacked this) | `#e0a35e` → `oklch(0.7595 0.1125 68.12)` | `#b5772a` → `oklch(0.6209 0.1185 67.64)` |
| `--warn-foreground` | `(derived: ink on warn)` | Text on warn fill | `oklch(0.1678 0.0185 59.35)` *(derived)* | `oklch(1 0 0)` *(derived)* |
| `--info` | `--info` | Informational | `#6ba3c4` → `oklch(0.6892 0.0763 235.31)` | `#3d7fa0` → `oklch(0.5673 0.0842 232.69)` |
| `--bg-tint` | `--bg-tint` | Faint canvas tint | `#16130b` → `oklch(0.1876 0.016 89.89)` | `#f2eee4` → `oklch(0.9495 0.014 88.68)` |
| `--surface-2` | `--surface-2` | Secondary fill step | `#29241a` → `oklch(0.2626 0.0192 84.45)` | `#f7f4ec` → `oklch(0.9673 0.0111 89.72)` |
| `--surface-hover` | `--surface-hover` | Hover fill step | `#302a1e` → `oklch(0.2878 0.0225 84.41)` | `#efeadd` → `oklch(0.9374 0.0181 89.36)` |
| `--elevated` | `--elevated` | Elevated surface (alias of popover) | `#2c2719` → `oklch(0.2739 0.0252 90.68)` | `#ffffff` → `oklch(1 0 0)` |
| `--ink-soft` | `--ink-soft` | Secondary text | `#d3c8b4` → `oklch(0.8364 0.0298 82.58)` | `#47402f` → `oklch(0.3735 0.029 88.25)` |
| `--ink-faint` | `--ink-faint` | Placeholders / hints (>=3:1) | `#857c66` → `oklch(0.5882 0.034 88.41)` | `#8c8168` → `oklch(0.6062 0.0385 87.06)` |
| `--line-strong` | `--line-strong` | Stronger hairline | `#6d603f70` → `oklch(0.493 0.0511 88.89 / 43.9%)` | `#c1b7a0` → `oklch(0.7815 0.0336 87.3)` |
| `--primary-hover` | `--accent-hover` | Terracotta hover | `#d16e46` → `oklch(0.6446 0.1363 42.01)` | `#923a17` → `oklch(0.4648 0.1278 40.19)` |
| `--primary-press` | `--accent-press` | Terracotta pressed | `#a94c28` → `oklch(0.5298 0.1322 40.61)` | `#7e3213` → `oklch(0.4192 0.1137 40.63)` |
| `--primary-soft` | `--accent-soft` | Low-alpha terracotta tint | `#c25c3422` → `oklch(0.593 0.1417 41.03 / 13.3%)` | `#a8461f16` → `oklch(0.5184 0.1391 40.44 / 8.6%)` |
| `--secondary-brand` | `--accent-2 (verdigris)` | Scarce brand secondary — knowledge affordances, links, alt entity family | `#6a9488` → `oklch(0.6321 0.0495 175.03)` | `#3f7a6b` → `oklch(0.5349 0.0668 175.13)` |
| `--secondary-brand-foreground` | `--accent-2-ink` | Text on verdigris | `#0b1310` → `oklch(0.1774 0.0136 169.62)` | `#ffffff` → `oklch(1 0 0)` |
| `--secondary-brand-hover` | `--accent-2-hover` | Verdigris hover | `#7ba699` → `oklch(0.6901 0.0503 174.17)` | `#356a5c` → `oklch(0.4832 0.0616 174.32)` |
| `--secondary-brand-soft` | `--accent-2-soft` | Low-alpha verdigris tint | `#6a948822` → `oklch(0.6321 0.0495 175.03 / 13.3%)` | `#3f7a6b16` → `oklch(0.5349 0.0668 175.13 / 8.6%)` |
| `--success-soft` | `--ok-soft` | Success tint | `#7fb0691f` → `oklch(0.7049 0.1118 136.48 / 12.2%)` | `#4f8a3f16` → `oklch(0.575 0.1242 139.32 / 8.6%)` |
| `--warn-soft` | `--warn-soft` | Warn tint | `#e0a35e1c` → `oklch(0.7595 0.1125 68.12 / 11%)` | `#b5772a16` → `oklch(0.6209 0.1185 67.64 / 8.6%)` |
| `--destructive-soft` | `--danger-soft` | Destructive tint | `#e06c5e1c` → `oklch(0.6662 0.1476 28.66 / 11%)` | `#c0503f14` → `oklch(0.574 0.1477 30.82 / 7.8%)` |
| `--edge-highlight` | `--edge-hi` | 1px top inner highlight on cards/raised surfaces | `#ffffff0f` → `oklch(1 0 0 / 5.9%)` | `#ffffffcc` → `oklch(1 0 0 / 80%)` |
| `--scrim` | `.scrim` bg | Dialog/Sheet overlay backdrop (themed, +2px blur — not pure black) | `#0009` → `oklch(0 0 0 / 60%)` | `#3a2f1c40` → `oklch(0.312 0.0348 80.58 / 25.1%)` |
| `--chart-1` | `--type-org = --accent` | Entity: Organization (terracotta) | `#c25c34` → `oklch(0.593 0.1417 41.03)` | `#a8461f` → `oklch(0.5184 0.1391 40.44)` |
| `--chart-2` | `--type-project = --accent-2` | Entity: Project (verdigris) | `#6a9488` → `oklch(0.6321 0.0495 175.03)` | `#3f7a6b` → `oklch(0.5349 0.0668 175.13)` |
| `--chart-3` | `--type-person` | Entity: Person (ochre) | `#c99a4e` → `oklch(0.7153 0.1092 77.5)` | `#a4772f` → `oklch(0.601 0.1042 75.87)` |
| `--chart-4` | `--type-concept` | Entity: Concept (plum) | `#b184b0` → `oklch(0.6715 0.0818 327.17)` | `#8f5f8e` → `oklch(0.5536 0.0908 327.42)` |
| `--chart-5` | `--type-event` | Entity: Event (olive) | `#7fa86a` → `oklch(0.6859 0.0979 135.51)` | `#5c7f48` → `oklch(0.5558 0.0899 134.93)` |
| `--loc-local` | `--accent` | Local — on your machine (terracotta) | `#c25c34` → `oklch(0.593 0.1417 41.03)` | `#a8461f` → `oklch(0.5184 0.1391 40.44)` |
| `--loc-self` | `--ink-mute` | Self-hosted — your own cloud (neutral) | `#a99e86` → `oklch(0.7022 0.0361 86.3)` | `#6a6150` → `oklch(0.4961 0.0284 83.32)` |
| `--loc-remote` | `--accent-2` | Managed — we host it (verdigris) | `#6a9488` → `oklch(0.6321 0.0495 175.03)` | `#3f7a6b` → `oklch(0.5349 0.0668 175.13)` |

## 5. Scales

**Radius — a 12px system** (adopted over the old 8px; `--radius: 0.75rem` = 12px).
Tailwind's `rounded-*` map to these via `@theme inline`:

| Token | Value | Use |
|---|---|---|
| `--radius-sm` | 8px | inputs, small buttons, chips |
| `--radius-md` | 10px | segmented controls |
| `--radius` / `--radius-lg` | 12px | cards, panels (the default) |
| `--radius-xl` | 18px | the composer, large surfaces |
| `--radius-pill` | 999px | badges, dots, toggles |

**Typography** — body 14px / line-height 1.55, OpenType features `cv02 cv03 cv04 cv11`. Fraunces
(display, via `.font-display` or `font-serif`), Inter (body, weights 400/450/500/600/700),
JetBrains Mono. Type steps: lede 18px, body 14px, metadata 12px; headings use the serif.

**Spacing** — Tailwind's 4px base scale; the rhythm is 8/12/14/16/18/22px gaps.

**Elevation** — a warm-black shadow scale (`--shadow-sm/md/lg/pop`) paired with
`--edge-highlight` (a 1px inner top highlight) so surfaces read as **lit raised material**, not
flat fills. The shadow alphas are exact hand-tuned values in **both** themes (guarded by
`src/theme/shadowScale.test.ts`). The **default `Card` is lit by the `.card-lit` utility** — the
lit-card box-shadow (`inset 0 1px 0 var(--edge-highlight), var(--shadow-sm)` in
one declaration), so every card gets the top-edge highlight, not just the ones that opted into the
old `.edge-highlight`. Use `.card-lit` (or the shadcn `Card`) for a raised surface; `.edge-highlight`
alone remains for surfaces that carry their own shadow (e.g. the composer / Sources rows).

**Motion** — the shared vocabulary lives in `src/lib/motion.ts`: the generic `spring`, `ease`,
`viewTransition`, `listContainer`/`listItem`, `tap`, **plus four bespoke springs** —
`springModal` (380/30), `springDrawer` (360/34), `springSwitch` (500/34), `springUnderline`
(400/32). The `ViewSwitcher` active
pill animates on `springUnderline`; the shadcn `Dialog`/`Sheet`/`Switch` use closely-tuned CSS
transitions of the modal/drawer/switch springs (an overshoot/decel bezier, not the flat
`duration-200`). Micro-interactions 150–200ms; springs for nav/active indicators/press. CSS-only
motifs in `index.css`: `.card-lit` (lit card), `.skeleton-shimmer` (moving gradient sweep, not an
opacity pulse), `.cite-marker` (inline terracotta citation chip), `.meander` (Greek-key motif),
`.kbd` (keyboard-key cap), `.pop-in`/`.ring-out` (save-delight), `.reveal` (scroll-reveal),
`.trace-edge` (retrieval trace), `.dot-live` (live pulse). **All respect `prefers-reduced-motion`**
(global `<MotionConfig reducedMotion="user">` + a CSS guard).

**Overlays** — the `Dialog`/`Sheet` backdrop is the themed **scrim** (`--scrim`: black 60% in dark,
a warm ink 25% in Paper — *not* pure black) with a 2px `backdrop-blur`. Large overlays (`Dialog`)
use the **18px** radius (`rounded-[18px]` = `--radius-lg`), sit on `--elevated` with `--shadow-pop`,
and enter on the modal spring's physics.

## 6. Accessibility — measured WCAG contrast

AA needs ≥ 4.5:1 for normal text, ≥ 3:1 for large text / non-text UI. Both themes, key pairs
(from `src/theme/palette.test.ts`, computed by `contrastRatio`):

| Pair | Dark | Light Paper |
|---|---|---|
| Body text / canvas | 16.94:1 | 14.13:1 |
| Body text / card | 14.66:1 | 15.26:1 |
| Secondary text / card | 10.15:1 | 10.02:1 |
| Metadata / card | 6.33:1 | 5.95:1 |
| Placeholder / card | 4.06:1 | 3.75:1 |
| Link (terracotta) / card | 4.82:1 | 5.75:1 |
| Verdigris link / card | 4.96:1 | 4.86:1 |
| Warn / card | 7.65:1 | 3.63:1 |
| Danger / card | 5.18:1 | 4.59:1 |
| Terracotta button label / fill | 4.46:1 | 5.90:1 |

Placeholders, the terracotta button label, and the warn/danger status colors are held to the 3:1
non-text-UI / large-text bar (they are icons, fills, or large labels — never body copy); everything
a user *reads* clears 4.5:1. These are hand-tuned values — do not "correct" them by
eye; adjust the palette + re-run the tests instead.

## 7. Component inventory

The Storybook catalog is the interactive reference. Three sections:

### Foundations (`src/theme/foundations/`)
Introduction, Colors (every token family, both themes), Typography, Scales (radius/spacing/
elevation), Motion.

### UI — the shadcn primitives (`src/components/ui/*.stories.tsx`)
All catalogued in their variants, grouped: **button**, **badge** (incl. the soft-tint status chips
`success`/`warn`/`info`/`softAccent` — the `.chip-ok`/`.chip-warn`/`.chip-accent` motifs),
**card** (lit by default); **form-controls** (input, textarea, label, checkbox, switch, slider);
**feedback** (alert, progress, skeleton — the shimmer sweep, separator); **navigation** (tabs,
toggle, toggle-group, select, accordion, tooltip); **overlays** (dialog, sheet — themed scrim + 18px
radius, popover, command, scroll-area); **toast** (the transient bottom-right stack — fire from
anywhere with `toast(text, tone)`; mount `<Toaster />` once, done in `AppShell`).

### Patterns — reusable pattern components (`src/components/patterns/`)
Real reusable React components (so the app reuses them, not re-derives):

| Component | What it is | When to use |
|---|---|---|
| `LocationBadge` | Honest hosting badge — local (terracotta) / self-hosted (neutral) / managed (verdigris) | Everywhere a brain appears. **Never auto-detected** — driven by an explicit edition flag. |
| `EntityDot` / `EntityTypeLabel` | Knowledge-graph type marker (org/project/person/concept/event) off `--chart-*` | Graph nodes, Library type-delineated results. |
| `BrandChip` / `BrandButton` / `Overline` | The scarce verdigris affordances | Knowledge affordances + editorial eyebrows. **Sparingly.** |
| `TraceNode` / `TraceLine` | Retrieval-transparency cue ("how stoa found this"); `hit` nodes glow verdigris | The provenance UI. |
| `SaveDelight` | Ingest "it's in your brain" celebration (CSS pop-in + ring-out) | On a successful save. |
| `ViewSwitcher` | Segmented control with a spring-animated active pill (`springUnderline`) | Library Overview · Pages · Concepts · Graph. |
| `Composer` / `ContextPill` | The one central input + inline brain/model pills + "+" ingest gesture | Home + Interact landing. |
| `CiteMarker` | Inline superscript terracotta citation chip (the `.cite-marker` motif) | Inline in answer/wiki prose + the Citations list; interactive (jumps to source) when given `onSelect`. |
| `Meander` | The Greek-key antiquity motif (verdigris, low opacity) | Hero / section dividers ONLY — never chrome. Use sparingly. |
| `Mark` / `Wordmark` / `BrainIcon` | The stoa colonnade mark, the serif wordmark, and the per-brain derived tile | Top bar, brand moments, brain lists. |

## 8. Usage rules

- **Terracotta is scarce.** One primary CTA per view; everything else is neutral (`secondary`/
  `outline`/`ghost`) or verdigris where it's a *knowledge* affordance.
- **Verdigris is rarer still.** It signals knowledge/managed/links — never generic chrome.
- **Reach for a token, not a hex.** If you're typing a color literal in a component, it belongs in
  the palette first (§2). Tailwind utilities exist for every token (`bg-primary`,
  `text-secondary-brand`, `border-line-strong`, `bg-chart-3`, `text-loc-local`, …).
- **Cards are lit material** — the default `Card` already carries `.card-lit` (edge highlight +
  shadow in one declaration); for a hand-rolled raised surface use `.card-lit`, not a flat fill.
- **Honor reduced motion** — use the shared `src/lib/motion.ts` constants; don't hand-roll
  durations that ignore the global `reducedMotion`.
- **Both themes, always.** Any new surface must read correctly in dark AND Paper — check it in the
  Storybook theme toolbar before you ship.
