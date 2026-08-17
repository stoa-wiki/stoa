import type { Meta, StoryObj } from "@storybook/react-vite";
import { Section } from "./Swatches";

/**
 * Design System → Foundations → Typography. The type system: Fraunces display serif for
 * headings/greetings, Inter for body, JetBrains Mono for code/keys. Body is 14px /
 * line-height 1.55 with the design's OpenType feature settings.
 */
const meta: Meta = {
  title: "Design System/Foundations/Typography",
  parameters: { layout: "fullscreen" },
  tags: ["autodocs"],
};
export default meta;
type Story = StoryObj;

const label = (t: string) => (
  <div style={{ fontSize: 11, color: "var(--muted-foreground)", fontFamily: "var(--font-mono)", marginBottom: 4 }}>
    {t}
  </div>
);

export const TypeScale: Story = {
  render: () => (
    <div style={{ maxWidth: 900, color: "var(--foreground)" }}>
      <Section title="Display serif — Fraunces (.font-display)">
        {label('.font-display · 30px · headings, greetings')}
        <div className="font-display" style={{ fontSize: 30, marginBottom: 18 }}>
          Everything you know, in one place.
        </div>
        {label(".font-display · 20px · section headings")}
        <div className="font-display" style={{ fontSize: 20, marginBottom: 18 }}>
          A brain is a container for what you know.
        </div>
      </Section>

      <Section title="Body — Inter (var(--font-sans))">
        {label("18px / 1.55 · lede")}
        <p style={{ fontSize: 18, lineHeight: 1.55, marginBottom: 14, color: "var(--ink-soft)" }}>
          Drop in documents; stoa extracts a maintained knowledge graph, cited wiki pages,
          and embeddings for hybrid retrieval.
        </p>
        {label("14px / 1.55 · body (base)")}
        <p style={{ fontSize: 14, lineHeight: 1.55, marginBottom: 14, color: "var(--foreground)" }}>
          The base body size. Warm off-white ink on a deep warm-black canvas in dark, dark
          ink on cream in the light "Paper" theme — both tuned for WCAG AA legibility.
        </p>
        {label("12px · metadata (--muted-foreground)")}
        <p style={{ fontSize: 12, color: "var(--muted-foreground)", marginBottom: 14 }}>
          Updated 2 hours ago · 24 sources · 142 entities
        </p>
        <div className="key-label" style={{ marginBottom: 4 }}>Key label (uppercase, tracked)</div>
      </Section>

      <Section title="Mono — JetBrains Mono (var(--font-mono))">
        <code style={{ fontFamily: "var(--font-mono)", fontSize: 13 }}>
          docker compose up → http://localhost:8000
        </code>
      </Section>

      <Section title="Weights (Inter)">
        {[400, 450, 500, 600, 700].map((w) => (
          <div key={w} style={{ fontWeight: w, fontSize: 16, marginBottom: 4 }}>
            {w} — The quick brown fox jumps over the lazy dog
          </div>
        ))}
      </Section>
    </div>
  ),
};
