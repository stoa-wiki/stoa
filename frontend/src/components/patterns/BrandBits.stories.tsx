import type { Meta, StoryObj } from "@storybook/react-vite";
import { Sparkles } from "lucide-react";
import { BrandButton, BrandChip, Overline } from "./BrandBits";

/**
 * Patterns → Brand bits (verdigris). The scarce secondary-brand affordances: a knowledge
 * chip, the secondary CTA, and the editorial overline. Verdigris is the antiquity
 * differentiator — use these SPARINGLY, never as general chrome.
 */
const meta: Meta = {
  title: "Patterns/Brand bits (verdigris)",
  tags: ["autodocs"],
  parameters: { layout: "padded" },
};
export default meta;
type Story = StoryObj;

export const Chip: Story = {
  render: () => (
    <div style={{ display: "flex", gap: 10 }}>
      <BrandChip>
        <Sparkles className="size-3" /> Concept
      </BrandChip>
      <BrandChip>Linked</BrandChip>
    </div>
  ),
};

export const Button: Story = {
  render: () => <BrandButton>Explore the graph</BrandButton>,
};

export const Overlines: Story = {
  render: () => (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <Overline tone="primary">How it works</Overline>
      <Overline tone="brand">Your knowledge, connected</Overline>
    </div>
  ),
};
