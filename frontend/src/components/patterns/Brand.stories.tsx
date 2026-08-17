import type { Meta, StoryObj } from "@storybook/react-vite";
import { Mark, Wordmark } from "./Wordmark";
import { BrainIcon } from "./BrainIcon";

/**
 * Patterns → Brand. The stoa identity marks: the `Mark` (a stylized colonnade — the Stoa's
 * columns, in terracotta), the `Wordmark` (mark + the Fraunces serif "stoa"), and `BrainIcon`
 * (per-brain monochrome tile, deterministically derived from the brain id). Ported from the
 * design's `Brand.tsx` / `BrainIcon.tsx`. Flip the theme toolbar — both read in dark + Paper.
 */
const meta: Meta = {
  title: "Patterns/Brand",
  tags: ["autodocs"],
  parameters: { layout: "padded" },
};
export default meta;
type Story = StoryObj;

export const TheMark: Story = {
  name: "Mark (colonnade)",
  render: () => (
    <div style={{ display: "flex", alignItems: "center", gap: 24 }}>
      <Mark size={24} />
      <Mark size={40} />
      <Mark size={64} />
    </div>
  ),
};

export const TheWordmark: Story = {
  name: "Wordmark",
  render: () => (
    <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
      <Wordmark size={18} />
      <Wordmark size={22} />
      <Wordmark size={32} />
    </div>
  ),
};

export const BrainIcons: Story = {
  name: "BrainIcon (derived per brain)",
  render: () => (
    <div style={{ display: "flex", flexWrap: "wrap", gap: 12 }}>
      {["Product & Strategy", "Research", "Personal", "Legal", "Engineering", "Marketing", "Finance", "Roadmap"].map(
        (seed) => (
          <div key={seed} style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 6, width: 96 }}>
            <BrainIcon seed={seed} size={20} tile={44} />
            <span style={{ fontSize: 11, color: "var(--muted-foreground)", textAlign: "center" }}>{seed}</span>
          </div>
        ),
      )}
    </div>
  ),
};
