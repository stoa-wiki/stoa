import type { Meta, StoryObj } from "@storybook/react-vite";
import { Meander } from "./Meander";
import { Overline } from "./BrandBits";

/**
 * Patterns → Meander. The Greek-key antiquity motif — a repeating key pattern in verdigris at
 * low opacity. Used SPARINGLY as a hero / section divider only, NEVER as chrome. Ported from
 * the design's `Meander.tsx` + the `.meander` utility.
 */
const meta = {
  title: "Patterns/Meander",
  component: Meander,
  tags: ["autodocs"],
  parameters: { layout: "padded" },
  args: { width: 220, height: 16 },
} satisfies Meta<typeof Meander>;
export default meta;
type Story = StoryObj<typeof meta>;

export const Divider: Story = {};

export const AsSectionRule: Story = {
  parameters: { controls: { disable: true } },
  render: () => (
    <div style={{ maxWidth: 560, textAlign: "center", display: "flex", flexDirection: "column", alignItems: "center", gap: 14 }}>
      <Overline tone="brand">Your knowledge, connected</Overline>
      <Meander width={200} />
      <p style={{ fontSize: 14.5, color: "var(--ink-soft)", lineHeight: 1.7 }}>
        Drop in documents; stoa extracts a maintained knowledge graph, cited wiki pages, and
        embeddings — then answers from them, with sources.
      </p>
    </div>
  ),
};

export const Widths: Story = {
  parameters: { controls: { disable: true } },
  render: () => (
    <div style={{ display: "flex", flexDirection: "column", gap: 16, alignItems: "flex-start" }}>
      {[120, 200, 320].map((w) => (
        <Meander key={w} width={w} />
      ))}
    </div>
  ),
};
