import type { Transition, Variants } from "motion/react";

/*
 * Shared motion vocabulary for stoa. Defined once, used everywhere, so the whole
 * app moves with one consistent feel rather than ad-hoc per-component tweaks.
 *
 * Reduced motion is handled globally by <MotionConfig reducedMotion="user"> in
 * main.tsx — it neutralizes transform/opacity animations for users who ask for
 * it, so individual variants don't each need to branch.
 */

/** Snappy, slightly-eased spring — the default feel for most transitions. */
export const spring: Transition = { type: "spring", stiffness: 420, damping: 34, mass: 0.7 };

/*
 * The 4 bespoke springs the design's `ui.tsx` tuned per-surface. Recovered VERBATIM as
 * named constants (they used to collapse to the one generic `spring` + flat CSS durations,
 * losing the distinct feel each overlay/control had). Each is the exact stiffness/damping
 * from the design so the port moves identically:
 *   - modal 380/30  (ui.tsx:87 — a firm, decisive pop)
 *   - drawer 360/34 (ui.tsx:123 — a slightly softer slide-in)
 *   - switch 500/34 (ui.tsx:199 — snappy thumb travel)
 *   - underline 400/32 (ui.tsx:181 — the segmented active-pill slide)
 */
/** Modal / centered Dialog spring (scale + fade + rise). Design `Modal`. */
export const springModal: Transition = { type: "spring", stiffness: 380, damping: 30 };
/** Right-side Drawer / Sheet slide-in spring. Design `Drawer`. */
export const springDrawer: Transition = { type: "spring", stiffness: 360, damping: 34 };
/** Toggle-switch thumb-travel spring. Design `Switch`. */
export const springSwitch: Transition = { type: "spring", stiffness: 500, damping: 34 };
/** Segmented-control active-pill (underline) slide spring. Design `Segmented`. */
export const springUnderline: Transition = { type: "spring", stiffness: 400, damping: 32 };

/** A quick ease for opacity/position fades where a spring would feel loose. */
export const ease: Transition = { duration: 0.18, ease: [0.22, 1, 0.36, 1] };

/** Page/view transition: fade + small upward slide. Pair with AnimatePresence
 *  mode="wait" keyed on the route so exit completes before enter. */
export const viewTransition: Variants = {
  initial: { opacity: 0, y: 8 },
  animate: { opacity: 1, y: 0, transition: ease },
  exit: { opacity: 0, y: -6, transition: { duration: 0.12 } },
};

/** Stagger container — children appear in a quick cascade. */
export const listContainer: Variants = {
  hidden: {},
  show: { transition: { staggerChildren: 0.04, delayChildren: 0.02 } },
};

/** Stagger child — fade + rise. Use inside a listContainer. */
export const listItem: Variants = {
  hidden: { opacity: 0, y: 10 },
  show: { opacity: 1, y: 0, transition: spring },
};

/** Subtle lift + press for primary interactive elements. */
export const tap = {
  whileHover: { y: -1 },
  whileTap: { scale: 0.97 },
  transition: spring,
} as const;
