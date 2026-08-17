import type { Meta, StoryObj } from "@storybook/react-vite";
import { useEffect, useState } from "react";
import { motion } from "motion/react";
import { listContainer, listItem, tap } from "@/lib/motion";
import { Section } from "./Swatches";

/**
 * Design System → Foundations → Motion. stoa's motion vocabulary is defined once in
 * `src/lib/motion.ts` (shared spring/ease/stagger/tap constants, same `motion` lib as the
 * design) plus a few CSS-only motifs in index.css. All respect reduced-motion globally
 * (<MotionConfig reducedMotion="user"> + a prefers-reduced-motion CSS guard).
 */
const meta: Meta = {
  title: "Design System/Foundations/Motion",
  parameters: { layout: "fullscreen" },
  tags: ["autodocs"],
};
export default meta;
type Story = StoryObj;

export const MotionVocabulary: Story = {
  render: function Render() {
    const [popKey, setPopKey] = useState(0);
    return (
      <div style={{ maxWidth: 900, color: "var(--foreground)" }}>
        <Section title="Spring + tap (nav, active indicators, primary buttons)">
          <motion.button
            {...tap}
            style={{
              padding: "10px 18px",
              borderRadius: "var(--radius-sm)",
              background: "var(--primary)",
              color: "var(--primary-foreground)",
              border: 0,
              fontWeight: 550,
              cursor: "pointer",
            }}
          >
            Hover + press me (spring)
          </motion.button>
          <p style={{ fontSize: 12, color: "var(--muted-foreground)", marginTop: 10 }}>
            <code>tap</code> = whileHover y:-1 + whileTap scale:0.97 · <code>spring</code> = stiffness
            420 / damping 34.
          </p>
        </Section>

        <Section title="Stagger list (listContainer / listItem)">
          <motion.ul
            key={popKey}
            variants={listContainer}
            initial="hidden"
            animate="show"
            style={{ listStyle: "none", padding: 0, margin: 0, display: "flex", flexDirection: "column", gap: 8 }}
          >
            {["Ingest", "Understand", "Reconcile", "Retrieve"].map((t) => (
              <motion.li
                key={t}
                variants={listItem}
                style={{
                  padding: "10px 14px",
                  borderRadius: "var(--radius-sm)",
                  background: "var(--card)",
                  border: "1px solid var(--border)",
                  boxShadow: "inset 0 1px 0 var(--edge-highlight)",
                }}
              >
                {t}
              </motion.li>
            ))}
          </motion.ul>
          <button
            onClick={() => setPopKey((k) => k + 1)}
            style={{ marginTop: 10, fontSize: 12, color: "var(--primary)", background: "transparent", border: 0, cursor: "pointer" }}
          >
            ↻ replay stagger
          </button>
        </Section>

        <Section title="Save-delight (CSS: .pop-in / .ring-out)">
          <div style={{ position: "relative", width: 64, height: 64 }}>
            <span
              key={popKey}
              className="pop-in"
              style={{
                position: "absolute",
                inset: 0,
                borderRadius: 999,
                background: "var(--secondary-brand)",
                display: "grid",
                placeItems: "center",
                color: "var(--secondary-brand-foreground)",
                fontWeight: 700,
              }}
            >
              ✓
            </span>
            <span
              key={`ring-${popKey}`}
              className="ring-out"
              style={{ position: "absolute", inset: 0, borderRadius: 999, border: "2px solid var(--secondary-brand)" }}
            />
          </div>
          <p style={{ fontSize: 12, color: "var(--muted-foreground)", marginTop: 10 }}>
            The "it's in your brain" ingest celebration. Fires on save; the same replay button
            above re-triggers it.
          </p>
        </Section>

        <Section title="Named springs (recovered from the prototype's ui.tsx)">
          <ul style={{ fontSize: 13, color: "var(--ink-soft)", lineHeight: 1.8 }}>
            <li><code>springModal</code> — 380 / 30 (Dialog: firm decisive pop)</li>
            <li><code>springDrawer</code> — 360 / 34 (Sheet: softer slide-in)</li>
            <li><code>springSwitch</code> — 500 / 34 (toggle thumb: snappy travel)</li>
            <li><code>springUnderline</code> — 400 / 32 (segmented active-pill slide)</li>
          </ul>
          <p style={{ fontSize: 12, color: "var(--muted-foreground)", marginTop: 8 }}>
            The overlays/switch use closely-tuned CSS transitions of these; the ViewSwitcher pill
            animates on <code>springUnderline</code> directly.
          </p>
        </Section>

        <Section title="Skeleton shimmer (CSS: .skeleton-shimmer)">
          <div style={{ display: "flex", flexDirection: "column", gap: 8, maxWidth: 320 }}>
            <div className="skeleton-shimmer" style={{ height: 22, width: "66%", borderRadius: 6 }} />
            <div className="skeleton-shimmer" style={{ height: 14, width: "100%", borderRadius: 6 }} />
            <div className="skeleton-shimmer" style={{ height: 14, width: "83%", borderRadius: 6 }} />
          </div>
          <p style={{ fontSize: 12, color: "var(--muted-foreground)", marginTop: 10 }}>
            A moving warm gradient sweep (surface-2 → surface-hover → surface-2), not an opacity pulse.
          </p>
        </Section>

        <Section title="Scroll-reveal (CSS: .reveal / .reveal.in)">
          <RevealDemo />
          <p style={{ fontSize: 12, color: "var(--muted-foreground)", marginTop: 10 }}>
            Landing elements fade + rise in, then persist. Add <code>.in</code> when the element
            enters the viewport (an IntersectionObserver on the real pages).
          </p>
        </Section>

        <Section title="Live status dot (CSS: .dot-live)">
          <div style={{ display: "flex", alignItems: "center", gap: 10, fontSize: 13, color: "var(--ink-soft)" }}>
            <span
              className="dot-live"
              style={{ width: 8, height: 8, borderRadius: 999, background: "var(--success)", display: "inline-block" }}
              aria-hidden
            />
            Ingesting… <span style={{ color: "var(--muted-foreground)" }}>(a soft pulse for in-flight states)</span>
          </div>
        </Section>

        <Section title="Keyboard key (CSS: .kbd)">
          <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, color: "var(--ink-soft)" }}>
            Open the command palette with <kbd className="kbd">⌘K</kbd>, dismiss with{" "}
            <kbd className="kbd">Esc</kbd>, submit with <kbd className="kbd">↵</kbd>.
          </div>
        </Section>

        <Section title="Durations & easing">
          <ul style={{ fontSize: 13, color: "var(--ink-soft)", lineHeight: 1.8 }}>
            <li>Micro-interactions: 150–200ms</li>
            <li>View transitions: fade + 8px slide (ease [0.22, 1, 0.36, 1])</li>
            <li>Springs for nav / active indicators / press</li>
            <li>All neutralized under <code>prefers-reduced-motion</code></li>
          </ul>
        </Section>
      </div>
    );
  },
};

/** Toggles `.reveal` ⇄ `.reveal.in` on an interval so the fade+rise is visible in the catalog. */
function RevealDemo() {
  const [shown, setShown] = useState(false);
  useEffect(() => {
    const t = setInterval(() => setShown((s) => !s), 1600);
    return () => clearInterval(t);
  }, []);
  return (
    <div style={{ display: "flex", gap: 10 }}>
      {[0, 1, 2].map((i) => (
        <div
          key={i}
          className={`reveal${shown ? " in" : ""}`}
          style={{
            transitionDelay: `${i * 90}ms`,
            padding: "14px 18px",
            borderRadius: "var(--radius-sm)",
            background: "var(--card)",
            border: "1px solid var(--border)",
            boxShadow: "inset 0 1px 0 var(--edge-highlight)",
            fontSize: 13,
            color: "var(--foreground)",
          }}
        >
          Node {i + 1}
        </div>
      ))}
    </div>
  );
}
