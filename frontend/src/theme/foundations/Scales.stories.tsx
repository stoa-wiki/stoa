import type { Meta, StoryObj } from "@storybook/react-vite";
import { Section } from "./Swatches";

/**
 * Design System → Foundations → Scales. Radius, spacing rhythm, elevation (shadow), and
 * the lit-material edge highlight — the structural tokens that give stoa its depth.
 */
const meta: Meta = {
  title: "Design System/Foundations/Scales",
  parameters: { layout: "fullscreen" },
  tags: ["autodocs"],
};
export default meta;
type Story = StoryObj;

const tile = (bg: string): React.CSSProperties => ({
  background: bg,
  border: "1px solid var(--border)",
  color: "var(--foreground)",
  display: "grid",
  placeItems: "center",
  fontSize: 11,
  fontFamily: "var(--font-mono)",
  minHeight: 64,
  padding: 12,
});

export const RadiusSpacingElevation: Story = {
  render: () => (
    <div style={{ maxWidth: 900, color: "var(--foreground)" }}>
      <Section title="Radius — 12px system (prototype scale)">
        <div style={{ display: "flex", gap: 16, flexWrap: "wrap", alignItems: "flex-end" }}>
          {[
            { name: "--radius-sm", v: "8px" },
            { name: "--radius-md", v: "10px" },
            { name: "--radius (lg)", v: "12px" },
            { name: "--radius-xl", v: "18px" },
            { name: "--radius-pill", v: "999px" },
          ].map((r) => (
            <div key={r.name} style={{ textAlign: "center" }}>
              <div
                style={{
                  width: 84,
                  height: 64,
                  background: "var(--primary-soft)",
                  border: "1px solid var(--primary)",
                  borderRadius: r.v === "999px" ? 999 : r.v,
                }}
              />
              <div style={{ fontSize: 11, marginTop: 6, fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                {r.name}
                <br />
                {r.v}
              </div>
            </div>
          ))}
        </div>
      </Section>

      <Section title="Spacing rhythm (4px base — Tailwind scale)">
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {[1, 2, 3, 4, 6, 8, 12].map((n) => (
            <div key={n} style={{ display: "flex", alignItems: "center", gap: 12 }}>
              <div style={{ width: n * 4, height: 16, background: "var(--secondary-brand)" }} />
              <code style={{ fontSize: 11, color: "var(--muted-foreground)" }}>
                {n} · {n * 4}px
              </code>
            </div>
          ))}
        </div>
      </Section>

      <Section title="Elevation — warm-black shadow scale + edge highlight">
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(160px,1fr))", gap: 20 }}>
          {["--shadow-sm", "--shadow-md", "--shadow-lg", "--shadow-pop"].map((s) => (
            <div
              key={s}
              className="edge-highlight"
              style={{
                ...tile("var(--card)"),
                borderRadius: "var(--radius)",
                boxShadow: `inset 0 1px 0 var(--edge-highlight), var(${s})`,
              }}
            >
              {s}
            </div>
          ))}
        </div>
        <p style={{ fontSize: 12, color: "var(--muted-foreground)", marginTop: 12 }}>
          Cards combine <code>inset 0 1px 0 var(--edge-highlight)</code> (a lit top edge) with a
          drop shadow so they read as raised material catching light, not flat fills.
        </p>
      </Section>
    </div>
  ),
};
